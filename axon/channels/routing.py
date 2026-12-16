"""Explicit channel case selection. Locked order: channel, inbox, conversation."""
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from architecture.profiles.validator import keys, require
from ..case_scope import allocate
from ..core.common import Conflict, digest
from ..models import Audit, Channel, ChannelDelivery, ChannelInput, ChannelThread, Conversation, Message, Outbox
from ..views import endpoint, member
from ..workflow import canonical_id, status


def _channel(request, tenant, channel_id):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    member(request, tenant, admin=True)
    return Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)


def _check(request, data, tenant, channel, thread, action, item=None):
    chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=thread.conversation_id)
    actor = member(request, tenant, admin=True)
    event = canonical_id(data["event_id"])
    require(type(data["expected_seq"]) is int and 0 <= data["expected_seq"] < 2**63, "expected_seq")
    reason = data["reason"]
    require(type(reason) is str and reason.strip() and len(reason) <= 500, "reason")
    key = f"{chat.pk}/{event}"
    signature = digest([action, str(actor.pk), str(thread.pk), str(item.pk) if item else None, data])
    previous = Outbox.objects.filter(tenant=tenant, conversation=chat, event_key=key).first()
    if previous:
        if previous.payload.get("digest") != signature:
            raise Conflict("event_collision")
        return chat, actor, key, signature, previous
    if thread.closed_at or not channel.enabled:
        raise Conflict("channel_unavailable")
    history = Message.objects.filter(tenant=tenant, conversation=chat)
    if (ChannelInput.objects.filter(tenant=tenant, channel=channel, pk=event).exists()
            or history.filter(event_id=event + "/client").exists()):
        raise Conflict("event_collision")
    if chat.pending_input:
        raise Conflict("interpretation_pending")
    latest = history.order_by("-seq").values_list("seq", flat=True).first() or 0
    if latest != data["expected_seq"]:
        raise Conflict("stale_history")
    return chat, actor, key, signature, None


def _can_open(chat, cases, thread, expected):
    require(type(expected) is int and expected > 0, "expected_cases")
    if chat.mode != "auto" or cases.filter(assignee__isnull=False).exists():
        raise Conflict("automation_stopped")
    if cases.count() != expected:
        raise Conflict("stale_cases")
    if ChannelDelivery.objects.filter(tenant_id=chat.tenant_id, thread=thread,
                                      state__in=("sending", "unknown")).exists():
        raise Conflict("delivery_unresolved")


@endpoint("POST")
def open_case(request, data, tenant, channel_id, thread_id):
    channel = _channel(request, tenant, channel_id)
    keys(data, {"event_id", "expected_seq", "expected_cases", "reason"}, "open_channel_case")
    thread = ChannelThread.objects.get(tenant=tenant, channel=channel, pk=thread_id)
    chat, actor, key, signature, previous = _check(request, data, tenant, channel, thread, "open_channel_case")
    cases = chat.cases.filter(tenant=tenant)
    if previous:
        return {**status(chat, cases.get(pk=previous.payload["case"])), "duplicate": True}
    _can_open(chat, cases, thread, data["expected_cases"])
    if ChannelInput.objects.filter(tenant=tenant, channel=channel, sender=thread.sender, public=False,
                                   state__in=("queued", "processing", "review")).exists():
        raise Conflict("input_pending")
    return allocate(chat, cases, data["event_id"], key, signature, actor=actor, reason=data["reason"].strip())


@endpoint("POST")
def route(request, data, tenant, channel_id, input_id):
    from .attention import clear
    from .review import pending_rows, queue_digest
    channel = _channel(request, tenant, channel_id)
    create = data.get("new_case") is True
    target = {"new_case", "expected_cases"} if create else {"case_id"}
    keys(data, {"event_id", "expected_seq", "reason"} | target | (data.keys() & {"expected_queue"}), "route")
    item = ChannelInput.objects.select_for_update().get(tenant=tenant, channel=channel,
                                                       pk=input_id, public=False, thread__isnull=False,
                                                       group_head__isnull=True)
    chat, actor, key, signature, previous = _check(request, data, tenant, channel, item.thread, "route", item)
    cases = chat.cases.filter(tenant=tenant)
    if previous:
        return {"case_id": previous.payload["case"], "state": item.state, "duplicate": True}
    if item.state != "review" or item.case_id:
        raise Conflict("input_not_awaiting_review")
    if ("expected_queue" in data or pending_rows(item).exists()) and data.get("expected_queue") != queue_digest(item):
        raise Conflict("queue_changed")
    prompts = ChannelDelivery.objects.filter(tenant=tenant, selection_for=item)
    if prompts.filter(state__in=("sending", "unknown")).exists():
        raise Conflict("delivery_unresolved")
    if create:
        _can_open(chat, cases, item.thread, data["expected_cases"])
        result = allocate(chat, cases, data["event_id"], key, signature, actor=actor,
                          reason=data["reason"].strip(), input_id=item.pk)
        case = cases.get(pk=result["case_id"])
    else:
        case = cases.get(pk=canonical_id(data["case_id"]))
    item.case, item.state = case, "queued"
    clear(item)
    prompts.filter(state="queued").update(state="cancelled", updated_at=timezone.now())
    item.save(update_fields=["case", "state", "updated_at"])
    details = {"event": data["event_id"], "action": "route", "input": str(item.pk), "case": str(case.pk),
               "case_number": case.number, "digest": signature}
    Audit.objects.create(tenant=tenant, actor=actor, topic="channel.input_routed",
                         payload={**details, "reason": data["reason"].strip()})
    if not create:
        Outbox.objects.create(tenant=tenant, conversation=chat, epoch=chat.epoch,
                              topic="channel.routed", event_key=key, payload=details)
    return {"case_id": case.pk, "state": item.state}

