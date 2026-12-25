"""Explicit, terminal closure of one channel conversation, independent of its sales stage."""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from architecture.profiles.validator import require
from ..core.common import Conflict, digest
from ..models import (Audit, Channel, ChannelDelivery, ChannelInput, ChannelThread,
                      Conversation, Membership, Message, Operation, Outbox)
from ..registry import turn_class
from ..workflow import canonical_id, guard_input_event, status


@transaction.atomic
def close_thread(tenant, chat_id, actor, data):
    """Caller supplies the authenticated membership. Enter before locking the chat."""
    if actor is None:
        raise PermissionDenied
    require({"action", "event_id"} <= set(data) <= {"action", "event_id", "expected_seq"}
            and data["action"] == "close", "keys")
    if "expected_seq" in data:
        require(type(data["expected_seq"]) is int and 0 <= data["expected_seq"] < 2**63, "expected_seq")
    event_id = canonical_id(data["event_id"])
    # Ingress, processing and sending first lock the same channel. Taking a
    # conversation lock first here would invert that order during delivery.
    threads = ChannelThread.objects.filter(tenant=tenant, conversation_id=chat_id)
    channel_id = threads.values_list("channel_id", flat=True).get()
    channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)
    chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=chat_id)
    thread = threads.select_for_update().get(channel=channel)
    actor = Membership.objects.filter(tenant=tenant, pk=actor.pk, enabled=True, user__is_active=True).first()
    if not actor or (actor.role != "admin" and (chat.mode != "human" or chat.owner_id != actor.pk)):
        raise PermissionDenied

    cases = chat.cases.filter(tenant=tenant)
    case = cases.get(number=1)
    if cases.exclude(assignee_id=chat.owner_id).exists():
        raise Conflict("projection_mismatch")
    guard_input_event(chat, event_id)
    key = f"{chat.pk}/{event_id}"
    signature = digest([str(actor.pk), data])
    records = Outbox.objects.filter(tenant=tenant, conversation=chat)
    previous = records.filter(event_key=key).first()
    if previous:
        if previous.payload["digest"] != signature:
            raise Conflict("event_collision")
        return {**status(chat, case), "closed_at": thread.closed_at, "duplicate": True}
    if thread.closed_at:
        raise Conflict("thread_closed")
    history = Message.objects.filter(tenant=tenant, conversation=chat)
    if history.filter(event_id=event_id + "/client").exists():
        raise Conflict("event_collision")
    if chat.pending_input or ChannelInput.objects.filter(
            tenant=tenant, channel=channel, sender=thread.sender, public=False,
            state__in=["queued", "processing", "review"]).exists():
        raise Conflict("input_pending")
    deliveries = ChannelDelivery.objects.filter(tenant=tenant, thread=thread)
    if deliveries.filter(state__in=["sending", "unknown"]).exists():
        raise Conflict("delivery_unresolved")
    if Operation.objects.filter(tenant=tenant, case__in=cases, state__in=["pending", "unknown"]).exists():
        raise Conflict("operation_unresolved")
    from ..aftercare_state import restrictions
    if any(restrictions(item)[0] for item in cases):
        raise Conflict("operation_unresolved")
    # Even in human mode a new message invalidates the last viewed history.
    require("expected_seq" in data, "expected_seq")
    latest = history.order_by("-seq").values_list("seq", flat=True).first() or 0
    if data["expected_seq"] != latest:
        raise Conflict("stale_history")

    now = timezone.now()
    cancelled = deliveries.filter(state="queued").update(state="cancelled", updated_at=now)
    records.filter(topic="assistant.send", state="queued").update(state="cancelled")
    thread.closed_at, thread.closed_by = now, actor
    thread.save(update_fields=["closed_at", "closed_by"])
    chat.epoch += 1
    chat.save(update_fields=["epoch"])
    # The case reducer must still reproduce the original stage, fields and
    # consent history. Closure belongs to the channel, not a business process.
    cases.update(updated_at=now)
    turn = turn_class(chat.version.config)(chat, actor, data, case=case)
    turn.event_id = event_id
    turn.message("system", "Сотрудник завершил диалог.")
    payload = {"case": str(case.pk), "event": event_id, "action": "close",
               "from": case.stage, "to": case.stage, "mode": chat.mode, "revision": case.revision,
               "thread": str(thread.pk), "closed_at": now.isoformat(), "cancelled": cancelled,
               "digest": signature}
    related = [str(pk) for pk in cases.exclude(pk=case.pk).values_list("pk", flat=True)]
    if related:
        payload["related_cases"] = related
    Audit.objects.create(tenant=tenant, actor=actor, topic="case.command", payload=payload)
    Outbox.objects.create(tenant=tenant, conversation=chat, epoch=chat.epoch,
                          topic="case.changed", event_key=key, payload=payload)
    return {**status(chat, case), "closed_at": now}
