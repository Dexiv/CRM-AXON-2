"""Recover a human conversation without restarting automated processing."""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from architecture.profiles.validator import keys, require
from .core.common import Conflict, digest
from .models import (Audit, Channel, ChannelDelivery, ChannelThread, Conversation,
                     Membership, Message, Outbox)
from .registry import turn_class
from .workflow import canonical_id, guard_input_event, status


def owner_status(chat):
    active = Membership.objects.filter(tenant_id=chat.tenant_id, pk=chat.owner_id,
                                       enabled=True, user__is_active=True)
    return {"owner": chat.owner_id, "owner_epoch": chat.epoch,
            "owner_unavailable": chat.mode == "human" and not active.exists()}


@transaction.atomic
def recover_owner(tenant, chat_id, actor, data):
    """Only the requesting administrator can become the new owner."""
    if not actor or actor.tenant_id != tenant.pk or actor.role != "admin":
        raise PermissionDenied
    keys(data, {"action", "event_id", "expected_owner", "expected_epoch"}, "recover_owner")
    require(data["action"] == "recover_owner" and type(data["expected_epoch"]) is int
            and 0 <= data["expected_epoch"] < 2**63, "recover_owner")
    event_id = canonical_id(data["event_id"])
    expected = canonical_id(data["expected_owner"])

    # Match delivery, reconciliation and closure lock order. Web chats have no channel.
    channel_id = ChannelThread.objects.filter(tenant=tenant, conversation_id=chat_id).values_list(
        "channel_id", flat=True).first()
    if channel_id:
        Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)
    chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=chat_id)
    if getattr(chat, "channel_thread", None) and chat.channel_thread.channel_id != channel_id:
        raise Conflict("channel_changed")
    cases = chat.cases.filter(tenant=tenant)
    case = cases.get(number=1)
    # Recheck both identities in one snapshot after waiting for any writer.
    roles = dict(Membership.objects.filter(tenant=tenant, pk__in=[actor.pk, chat.owner_id],
                                          enabled=True, user__is_active=True).values_list("pk", "role"))
    if roles.get(actor.pk) != "admin":
        raise PermissionDenied
    guard_input_event(chat, event_id)
    key = f"{chat.pk}/{event_id}"
    signature = digest([str(actor.pk), data])
    records = Outbox.objects.filter(tenant=tenant, conversation=chat)
    previous = records.filter(event_key=key).first()
    if previous:
        if previous.payload["digest"] != signature:
            raise Conflict("event_collision")
        return {**status(chat, case), **owner_status(chat), "duplicate": True,
                "cancelled": previous.payload["cancelled"]}
    # An interrupted interpretation may have written its input without an outbox record.
    if Message.objects.filter(tenant=tenant, conversation=chat, event_id=event_id + "/client").exists():
        raise Conflict("event_collision")
    if channel_id and chat.channel_thread.closed_at:
        raise Conflict("thread_closed")
    if chat.mode != "human":
        raise Conflict("not_human")
    if chat.epoch != data["expected_epoch"] or str(chat.owner_id) != expected:
        raise Conflict("stale_owner")
    if cases.exclude(assignee_id=chat.owner_id).exists():
        raise Conflict("projection_mismatch")
    if chat.owner_id in roles:
        raise Conflict("owner_available")

    cancelled = 0
    if channel_id:
        deliveries = ChannelDelivery.objects.filter(tenant=tenant, conversation=chat)
        if deliveries.filter(state__in=("sending", "unknown")).exists():
            raise Conflict("delivery_unresolved")
        cancelled = deliveries.filter(state="queued").update(state="cancelled", updated_at=timezone.now())
    records.filter(topic="assistant.send", state="queued").update(state="cancelled")
    chat.owner = case.assignee = actor
    chat.epoch += 1
    chat.save(update_fields=["owner", "epoch"])
    case.save(update_fields=["assignee", "updated_at"])
    cases.exclude(pk=case.pk).update(assignee=actor, updated_at=timezone.now())
    # No reducer event. Historical employee messages keep their original authors.
    turn = turn_class(chat.version.config)(chat, actor, data, case=case)
    turn.event_id = event_id
    turn.message("system", "Администратор принял диалог вместо недоступного сотрудника.")
    payload = {"case": str(case.pk), "event": event_id, "action": data["action"],
               "from": case.stage, "to": case.stage, "mode": chat.mode, "revision": case.revision,
               "previous_owner": expected, "owner": str(actor.pk), "owner_epoch": chat.epoch,
               "reason": "owner_unavailable", "cancelled": cancelled, "digest": signature}
    related = [str(pk) for pk in cases.exclude(pk=case.pk).values_list("pk", flat=True)]
    if related:
        payload["related_cases"] = related
    Audit.objects.create(tenant=tenant, actor=actor, topic="case.command", payload=payload)
    Outbox.objects.create(tenant=tenant, conversation=chat, epoch=chat.epoch,
                          topic="case.changed", event_key=key, payload=payload)
    return {**status(chat, case), **owner_status(chat), "cancelled": cancelled}
