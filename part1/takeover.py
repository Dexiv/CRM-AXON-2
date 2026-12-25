"""«Перехватить диалог»: the administrator takes an assistant-led conversation (plan, package 5).

AXON lets staff take only a conversation that waits for a person. The takeover therefore runs the same
two core commands as E01 (staff_intake._hand_to): the core's own `handoff` with the reason `staff_takeover`
(as a system turn, like recovery and E01 do) and then the administrator's `take`. Mode, owner, epoch,
case events, the system messages, audit and outbox are written by AXON's Turn.run; queued assistant
deliveries are cancelled by the core's own rules (an assistant reply is never sent in human mode).

Locks: the channel first, then the conversation (the core's order). Idempotent: one event key gives the two
command keys (uuid5), a repeat answers duplicate=true. Employees do not see assistant-led conversations
(decision 6), so only an administrator may take over.
"""
from uuid import NAMESPACE_URL, UUID, uuid5

from architecture.profiles.validator import keys, require

REASON = "staff_takeover"


def parse(data: dict) -> str:
    keys(data, {"event_id"}, "takeover")
    event = data["event_id"]
    require(type(event) is str, "event_id")
    try:
        require(str(UUID(event)) == event, "event_id")
    except ValueError:
        raise ValueError("event_id") from None
    return event


def command_keys(event: str) -> tuple[str, str]:
    return str(uuid5(NAMESPACE_URL, f"{event}/takeover-handoff")), str(uuid5(NAMESPACE_URL, f"{event}/takeover-take"))


def takeover(request, data, tenant, chat_id) -> dict:
    from django.core.exceptions import PermissionDenied
    from axon import views
    from axon.models import Channel, ChannelThread, Conversation
    from axon.registry import turn_class
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    event = parse(data)
    if actor.role != "admin":
        raise PermissionDenied
    thread = ChannelThread.objects.filter(tenant=tenant, conversation_id=chat_id).first()
    if thread:
        Channel.objects.select_for_update().get(tenant=tenant, pk=thread.channel_id)
    chat = Conversation.objects.select_for_update(of=("self",)).select_related("version").get(tenant=tenant, pk=chat_id)
    case = chat.cases.filter(tenant=tenant).order_by("number").first()
    handoff_key, take_key = command_keys(event)
    handler = turn_class(chat.version.config)
    handoff = handler(chat, None, {"action": "handoff", "event_id": handoff_key}, case=case)
    handoff.manual_reason = REASON
    first = handoff.run()
    result = handler(chat, actor, {"action": "take", "event_id": take_key, "case_id": str(case.pk)}, case=case).run()
    return {**result, "duplicate": bool(first.get("duplicate") and result.get("duplicate")), "owner": chat.owner_id}
