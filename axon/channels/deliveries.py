"""Administrative reconciliation. Provider receipts are verified by a person, never inferred."""
import re
from uuid import UUID

from django.utils import timezone

from architecture.profiles.validator import keys, require
from ..core.common import Conflict, digest
from ..models import Audit, Channel, ChannelDelivery, Conversation, Message
from ..views import endpoint, member
from ..workflow import canonical_id
from .worker import expire_sending

DECISION = "channel.delivery_reconciled"
CANCELLED = "channel.delivery_cancelled"
STATES = ("queued", "sending", "unknown", "sent", "failed", "cancelled", "all")
EVIDENCE = {"sent": "provider_receipt", "failed": "provider_rejection"}


def _deliveries(channel):
    return ChannelDelivery.objects.filter(tenant_id=channel.tenant_id, thread__channel=channel)


def _describe(row):
    if row.selection_for_id:
        return {"id": row.pk, "chat_id": row.conversation_id, "thread_id": row.thread_id,
                "message_id": None, "seq": None, "author": "routing", "case_number": None,
                "selection_for": row.selection_for_id, "state": row.state,
                "external_id": row.external_id or None, "created_at": row.created_at, "updated_at": row.updated_at}
    return {"id": row.pk, "chat_id": row.conversation_id, "thread_id": row.thread_id,
            "message_id": row.message_id, "seq": row.message.seq, "author": row.message.author,
            "case_number": row.message.case_number,
            "state": row.state, "external_id": row.external_id or None,
            "created_at": row.created_at, "updated_at": row.updated_at}


def _reviews(channel, ids):
    rows = Audit.objects.filter(tenant_id=channel.tenant_id, topic__in=[DECISION, CANCELLED],
                                payload__channel=str(channel.pk), payload__delivery__in=ids)
    return {row.payload["delivery"]: {**row.payload, "actor": row.actor_id, "at": row.created_at}
            for row in rows}


@endpoint("GET")
def deliveries(request, data, tenant, channel_id):
    member(request, tenant, admin=True)
    channel = Channel.objects.get(tenant=tenant, pk=channel_id)
    state = request.GET.get("state", "unknown")
    offset = int(request.GET.get("offset", "0"))
    require(state in STATES and 0 <= offset <= 10**7, "delivery_filter")
    rows = _deliveries(channel)
    if state != "all":
        rows = rows.filter(state=state)
    page = list(rows.select_related("message").order_by("-updated_at", "-pk")[offset:offset + 100])
    reviews = _reviews(channel, [str(row.pk) for row in page])
    return {"deliveries": [{**_describe(row), "review": reviews.get(str(row.pk))} for row in page]}


@endpoint("POST")
def mark_unknown(request, data, tenant, channel_id, delivery_id):
    """Inspect one abandoned send even if outbound transport has been disabled."""
    member(request, tenant, admin=True)
    keys(data, {"event_id"}, "mark_unknown")
    event = canonical_id(data["event_id"])
    channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)
    rows = _deliveries(channel).filter(pk=delivery_id)
    row = rows.select_for_update(of=("self",)).select_related("message").get()
    actor = member(request, tenant, admin=True)
    topic = "channel.send_expired"
    previous = Audit.objects.filter(tenant=tenant, topic=topic, payload__channel=str(channel.pk),
                                    payload__event_id=event).first()
    if previous:
        if previous.actor_id != actor.pk or previous.payload["delivery"] != str(row.pk):
            raise Conflict("event_collision")
        return {"delivery": _describe(row), "duplicate": True}
    if not expire_sending(rows):
        raise Conflict("delivery_not_stale")
    Audit.objects.create(tenant=tenant, actor=actor, topic=topic,
                         payload={"channel": str(channel.pk), "delivery": str(row.pk), "event_id": event,
                                  "started": row.updated_at.isoformat(), "outcome": "unknown"})
    row.refresh_from_db()
    return {"delivery": _describe(row)}


def _snapshot(rows):
    # Include automated messages in the fingerprint too. A newly committed
    # response invalidates the review, even if no human replies changed.
    ids = [(str(pk), author) for pk, author in rows.order_by("message__seq", "pk")
           .values_list("pk", "message__author")]
    employees = [key for key, author in ids if author == "employee"]
    return {"digest": digest(ids), "employee_ids": employees, "automatic_count": len(ids) - len(employees)}


def _validate(data, provider):
    outcome = data.get("outcome")
    require(type(outcome) is str and outcome in EVIDENCE, "outcome")
    required = {"event_id", "outcome", "basis", "evidence_id", "queue_digest", "cancel_employee"}
    keys(data, required | ({"external_id"} if outcome == "sent" else set()), "reconciliation")
    require(data["basis"] == EVIDENCE[outcome], "basis")
    for field in ("event_id", "evidence_id"):
        require(UUID(canonical_id(data[field])).int != 0, field)
    require(type(data["queue_digest"]) is str and re.fullmatch("[0-9a-f]{64}", data["queue_digest"]),
            "queue_digest")
    cancelled = data["cancel_employee"]
    require(type(cancelled) is list, "cancel_employee")
    for key in cancelled:
        canonical_id(key)
    require(len(set(cancelled)) == len(cancelled), "cancel_employee")
    if outcome == "sent":
        key = data["external_id"]
        require(type(key) is str, "external_id")
        if provider == "telegram":
            require(re.fullmatch("[1-9][0-9]{0,18}", key) and int(key) < 2**63, "external_id")
        else:
            require(re.fullmatch(r"[A-Za-z0-9_.:=+/\-]{1,256}", key) and "://" not in key, "external_id")


@endpoint("GET", "POST")
def reconcile(request, data, tenant, channel_id, delivery_id):
    member(request, tenant, admin=True)
    # Same lock order as sending. The conversation lock also serializes manual
    # replies, which can be enqueued without locking the channel first.
    channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)
    deliveries = _deliveries(channel)
    row = deliveries.select_for_update(of=("self",)).select_related("message").get(pk=delivery_id)
    chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=row.conversation_id)
    actor = member(request, tenant, admin=True)
    thread = deliveries.filter(thread_id=row.thread_id)
    queued = thread.filter(state="queued")
    if request.method == "GET":
        return {"delivery": _describe(row), "review": _reviews(channel, [str(row.pk)]).get(str(row.pk)),
                "queue": _snapshot(queued) if row.state == "unknown" else None}

    _validate(data, channel.provider)
    signature = digest([str(actor.pk), str(row.pk), data])
    previous = Audit.objects.filter(tenant=tenant, topic=DECISION, payload__channel=str(channel.pk),
                                    payload__event_id=data["event_id"]).first()
    if previous:
        if previous.payload["digest"] != signature:
            raise Conflict("event_collision")
        return {"delivery": _describe(row), "review": previous.payload, "duplicate": True}
    if row.state != "unknown":
        raise Conflict("delivery_not_unknown")
    # The worker committed the input, but its reply may not yet be in the reviewed queue.
    if chat.pending_input is not None:
        raise Conflict("input_pending")
    if thread.filter(state="sending").exists():
        raise Conflict("delivery_in_progress")
    external = data.get("external_id", "")
    if external and thread.exclude(pk=row.pk).filter(external_id=external).exists():
        raise Conflict("receipt_conflict")

    current = _snapshot(queued)
    if (data["queue_digest"] != current["digest"]
            or set(data["cancel_employee"]) != set(current["employee_ids"])):
        raise Conflict("queue_changed")
    evidence = {"manual": True, "channel": str(channel.pk), "chat": str(row.conversation_id),
                "event_id": data["event_id"], "evidence_id": data["evidence_id"], "basis": data["basis"],
                "decision_delivery": str(row.pk)}
    # A reconciliation must not silently release old replies. All employee
    # messages require explicit cancellation and every cancellation is auditable.
    cancellations = [
        Audit(tenant=tenant, actor=actor, topic=CANCELLED,
              payload={**evidence, "delivery": str(pk), "outcome": "cancelled",
                       "reason": "employee_cancel_confirmed" if author == "employee" else "stale_automatic"})
        for pk, author in queued.values_list("pk", "message__author")
    ]
    if cancellations:
        if queued.update(state="cancelled", updated_at=timezone.now()) != len(cancellations):
            raise Conflict("queue_changed")
        Audit.objects.bulk_create(cancellations, batch_size=100)
    if cancellations and row.message_id:
        # Service prompts have no case. Their reconciliation stays in the audit log.
        # No delivery is created for this local history entry.
        seq = Message.objects.filter(tenant=tenant, conversation=chat).order_by("-seq").first().seq
        Message.objects.create(
            tenant=tenant, conversation=chat, case_number=row.message.case_number, author="system", seq=seq + 1,
            event_id=f"delivery/{row.pk}/review",
            body=(f"После ручной сверки сообщения №{row.message.seq} сняты с отправки "
                  f"ответы сотрудника ({len(current['employee_ids'])}) и ассистента "
                  f"({current['automatic_count']}). Проверьте переписку перед новым ответом."),
        )
    row.state, row.external_id = data["outcome"], external
    row.save(update_fields=["state", "external_id", "updated_at"])
    decision = {**evidence, "delivery": str(row.pk), "outcome": row.state, "digest": signature,
                "queue_digest": current["digest"], "cancelled_employee": len(current["employee_ids"]),
                "cancelled_automatic": current["automatic_count"]}
    Audit.objects.create(tenant=tenant, actor=actor, topic=DECISION, payload=decision)
    return {"delivery": _describe(row), "review": decision}
