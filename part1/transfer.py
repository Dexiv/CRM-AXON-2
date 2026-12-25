"""E05: hand a conversation over to an active colleague, one by one or in a batch.

The unit of the operation is the conversation: its owner, epoch and every case move together,
as in AXON's own `take` and `ownership.recover_owner`. AXON has no command for a transfer
between two active staff members (recover_owner only lets an administrator take over from an
unavailable owner), so this module follows recover_owner step by step: the same lock order
(channel, then conversation), expected owner and epoch, idempotency through an outbox key,
cancellation of queued channel deliveries of the former owner, a system message and a
`case.command` audit record that the case history already shows.

Each conversation of a batch runs in its own savepoint: a refused item leaves the others applied,
and its result says why. A retry resends only the refused items under their original keys.
"""
from uuid import UUID

from architecture.profiles.validator import keys, require

LIMIT = 20
ITEM = {"chat_id", "expected_owner", "expected_epoch", "event_id"}
MESSAGE = "Диалог передан другому сотруднику."


def _uuid(value: object, path: str) -> str:
    require(isinstance(value, str), path)
    try:
        ok = str(UUID(value)) == value
    except ValueError:
        ok = False
    require(ok, path)
    return value


def parse_batch(data: dict) -> tuple[str, list[dict]]:
    keys(data, {"target", "items"}, "transfer")
    target = _uuid(data["target"], "target")
    items = data["items"]
    require(type(items) is list and 0 < len(items) <= LIMIT, "items")
    for i, item in enumerate(items):
        path = f"items[{i}]"
        require(type(item) is dict and item.keys() == ITEM, path)
        for name in ("chat_id", "expected_owner", "event_id"):
            _uuid(item[name], f"{path}.{name}")
        epoch = item["expected_epoch"]
        require(type(epoch) is int and 0 <= epoch < 2**63, f"{path}.expected_epoch")
    require(len({i["chat_id"] for i in items}) == len(items), "items.duplicate_chat")
    require(len({i["event_id"] for i in items}) == len(items), "items.duplicate_event")
    return target, items


def signature(actor_id, chat_id, target) -> str:
    """Independent of the expected epoch: a retry after `stale_owner` keeps its key."""
    from axon.core.common import digest
    return digest(["part1.transfer", str(actor_id), str(chat_id), str(target)])


def lockable_ids(role: str, chat_ids: list, *, owned: set, replayed: set) -> list:
    """An administrator may lock what they name; an employee only own conversations and own earlier transfers,
    so naming someone else's ids cannot stall their deliveries and commands (the refusal is the same not_found)."""
    if role == "admin":
        return list(chat_ids)
    return [c for c in chat_ids if c in owned or c in replayed]


def _candidates(tenant, actor, items) -> list:
    from axon.models import Conversation, Outbox
    ids = [i["chat_id"] for i in items]
    if actor.role == "admin":
        return ids
    owned = {str(pk) for pk in Conversation.objects.filter(tenant=tenant, pk__in=ids, owner=actor)
             .values_list("pk", flat=True)}
    keys = [f"{i['chat_id']}/{i['event_id']}" for i in items]
    replayed = {key.split("/")[0] for key in Outbox.objects.filter(tenant=tenant, event_key__in=keys)
                .values_list("event_key", flat=True)}
    # The owner is checked again on the locked row (_check): a conversation that changed hands meanwhile is refused.
    return lockable_ids(actor.role, ids, owned=owned, replayed=replayed)


def _lock(tenant, chat_ids):
    """Channels first, then conversations, each in key order: AXON's lock order, without cycles in a batch."""
    from axon.models import Channel, ChannelThread, Conversation
    channels = set(ChannelThread.objects.filter(tenant=tenant, conversation_id__in=chat_ids)
                   .values_list("channel_id", flat=True))
    list(Channel.objects.select_for_update().filter(tenant=tenant, pk__in=channels).order_by("pk"))
    return {str(c.pk): c for c in Conversation.objects.select_for_update(of=("self",))
            .filter(tenant=tenant, pk__in=chat_ids).select_related("version").order_by("pk")}


def related(tenant, chat):
    return [{"id": c.pk, "case_number": c.number}
            for c in chat.cases.filter(tenant=tenant).order_by("number")]


def _state(tenant, chat):
    from axon.models import Membership
    name = (Membership.objects.filter(tenant=tenant, pk=chat.owner_id).values_list("user__username", flat=True).first()
            if chat.owner_id else None)
    return {"chat_id": chat.pk, "mode": chat.mode, "owner": chat.owner_id, "owner_name": name,
            "owner_epoch": chat.epoch, "cases": related(tenant, chat)}


def _check(tenant, actor, target, item, chat):
    """Every refusal of one conversation; nothing is written before all of them pass."""
    from django.core.exceptions import ObjectDoesNotExist
    from axon.core.common import Conflict
    from axon.models import ChannelDelivery, Message
    from axon.workflow import closed_at, guard_input_event
    if chat is None or not (actor.role == "admin" or chat.owner_id == actor.pk):
        raise ObjectDoesNotExist
    guard_input_event(chat, item["event_id"])
    if Message.objects.filter(tenant=tenant, conversation=chat, event_id=item["event_id"] + "/client").exists():
        raise Conflict("event_collision")
    if closed_at(chat):
        raise Conflict("thread_closed")
    if chat.mode != "human":
        raise Conflict("not_human")
    if chat.epoch != item["expected_epoch"] or str(chat.owner_id) != item["expected_owner"]:
        raise Conflict("stale_owner")
    if str(chat.owner_id) == target:
        raise Conflict("same_owner")
    if chat.cases.filter(tenant=tenant).exclude(assignee_id=chat.owner_id).exists():
        raise Conflict("projection_mismatch")
    if ChannelDelivery.objects.filter(tenant=tenant, conversation=chat, state__in=("sending", "unknown")).exists():
        raise Conflict("delivery_unresolved")


def _apply(tenant, actor, target, item, chat, sign):
    from django.utils import timezone
    from axon.models import Audit, ChannelDelivery, Outbox
    from axon.registry import turn_class
    previous_owner, event = str(chat.owner_id), item["event_id"]
    now = timezone.now()
    cancelled = ChannelDelivery.objects.filter(tenant=tenant, conversation=chat, state="queued").update(
        state="cancelled", updated_at=now)
    chat.owner_id = target
    chat.epoch += 1
    chat.save(update_fields=["owner", "epoch"])
    cases = chat.cases.filter(tenant=tenant)
    cases.update(assignee_id=target, updated_at=now)
    case = cases.get(number=1)
    # No reducer event: the deal journal, submission and earlier messages keep their authors.
    turn = turn_class(chat.version.config)(chat, actor, {"action": "transfer", "event_id": event}, case=case)
    turn.event_id = event
    turn.message("system", MESSAGE)
    payload = {"case": str(case.pk), "event": event, "action": "transfer", "from": case.stage, "to": case.stage,
               "mode": chat.mode, "revision": case.revision, "chat": str(chat.pk), "previous_owner": previous_owner,
               "owner": target, "owner_epoch": chat.epoch, "cancelled": cancelled, "digest": sign}
    others = [str(pk) for pk in cases.exclude(pk=case.pk).values_list("pk", flat=True)]
    if others:
        payload["related_cases"] = others
    Audit.objects.create(tenant=tenant, actor=actor, topic="case.command", payload=payload)
    Outbox.objects.create(tenant=tenant, conversation=chat, epoch=chat.epoch, topic="case.changed",
                          event_key=f"{chat.pk}/{event}", payload=payload)
    return cancelled


def transfer_one(tenant, actor, target, item, chat):
    """One conversation inside the caller's savepoint. Returns its result row."""
    from axon.core.common import Conflict
    from axon.models import Outbox
    sign = signature(actor.pk, item["chat_id"], target)
    previous = Outbox.objects.filter(tenant=tenant, event_key=f"{item['chat_id']}/{item['event_id']}").first()
    if previous:
        if previous.payload.get("digest") != sign:
            raise Conflict("event_collision")
        # A sender who has handed the conversation off learns nothing about it from a replay.
        if actor.role == "admin" or chat.owner_id == actor.pk:
            return {**_state(tenant, chat), "ok": True, "duplicate": True}
        return {"chat_id": chat.pk, "ok": True, "duplicate": True}
    _check(tenant, actor, target, item, chat)
    cancelled = _apply(tenant, actor, target, item, chat, sign)
    return {**_state(tenant, chat), "ok": True, "cancelled": cancelled}


def _failure(tenant, item, chat, code, visible):
    row = {"chat_id": item["chat_id"], "ok": False, "error": code}
    # The current owner and epoch let the retry go on deliberately after a stale refusal.
    return {**_state(tenant, chat), **row} if visible else row


def batch(tenant, actor, data):
    from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
    from django.db import transaction
    from axon.core.common import Conflict
    from axon.models import Membership
    target, items = parse_batch(data)
    chats = _lock(tenant, _candidates(tenant, actor, items))
    # The runtime role may only read memberships (no FOR SHARE without UPDATE privilege), as in AXON's recover_owner.
    roles = dict(Membership.objects.filter(tenant=tenant, pk__in=[actor.pk, target], enabled=True,
                                          user__is_active=True).values_list("pk", "role"))
    if roles.get(actor.pk) != actor.role:
        raise PermissionDenied
    if UUID(target) not in roles:
        raise Conflict("target_unavailable")
    results = []
    for item in items:
        chat = chats.get(item["chat_id"])
        visible = chat is not None and (actor.role == "admin" or chat.owner_id == actor.pk)
        try:
            with transaction.atomic():
                results.append(transfer_one(tenant, actor, target, item, chat))
        except Conflict as error:
            results.append(_failure(tenant, item, chat, str(error), visible))
        except (ObjectDoesNotExist, PermissionDenied):
            results.append(_failure(tenant, item, chat, "not_found", False))
    return {"target": target, "results": results}


def preview(tenant, actor, chat_ids):
    """Related cases and the current owner of the conversations the actor may transfer."""
    from axon import views
    from axon.models import Conversation
    for chat_id in chat_ids:
        _uuid(chat_id, "chat")
    require(0 < len(chat_ids) <= LIMIT and len(set(chat_ids)) == len(chat_ids), "chat")
    visible = views.accessible(tenant, actor).filter(conversation_id__in=chat_ids).values("conversation_id")
    rows = Conversation.objects.filter(tenant=tenant, pk__in=visible).order_by("created_at", "pk")
    return {"conversations": [_state(tenant, c) for c in rows if actor.role == "admin" or c.owner_id == actor.pk]}


def team(tenant):
    """Enabled colleagues a conversation can be handed to. No contacts, only the login and the role."""
    from axon.models import Membership
    rows = (Membership.objects.filter(tenant=tenant, enabled=True, user__is_active=True)
            .select_related("user").order_by("user__username"))
    return {"members": [{"id": m.pk, "name": m.user.username, "role": m.role} for m in rows]}
