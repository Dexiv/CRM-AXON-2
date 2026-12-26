"""«Оформить заявку из диалога»: the staff request of E01 made on the EXISTING case of a channel dialogue.

A messenger guest cannot confirm a request by the core's rules (no explicit confirmation in free text), so
a staff member makes it (plan, section 3, variant A): the facts the assistant collected (the case's fields)
are offered for review and correction, validated like E01 against the fields of the version the
conversation is pinned to, and stored as the same append-only staff snapshot (topic part1.staff_intake,
kind created, source `channel`, origin `dialogue`). The case facts themselves stay the guest's (as in E01).
The conversation's history gets the system message «Создана заявка №N» through the core's Turn.message,
as transfer.py writes its system message.

Who: only who may open the case (administrator or assignee, axon.views.accessible). When: the dialogue
is led by a person (waiting or human: a request is made after the assistant handed over or was taken
over), the thread is open and the case has no staff snapshot yet. Lock order: channel, conversation, case.
Idempotent through the E01 event key (same key and body answer again, another body is refused).
"""
from architecture.profiles.validator import keys, require

MESSAGE = "Создана заявка №{number}"


def parse(data: dict) -> dict:
    from staff_intake import COMMENT_LIMIT, _text, _uuid
    keys(data, {"facts", "event_id"} | ({"comment"} & data.keys()), "dialogue_request")
    require(type(data["facts"]) is dict, "facts")
    return {"facts": data["facts"], "comment": _text(data.get("comment", ""), COMMENT_LIMIT, "comment", empty=True),
            "event": _uuid(data["event_id"], "event_id")}


def prefill(fields: list, collected: dict) -> dict:
    """The collected facts a staff member starts from: profile fields only, each valid by its definition."""
    from staff_intake import clean_facts
    result = {}
    for key, value in collected.items():
        try:
            result.update(clean_facts(fields, {key: value}))
        except (ValueError, TypeError):
            continue
    return result


def message_text(number: int) -> str:
    return MESSAGE.format(number=number)


def refusal(*, mode: str, closed: bool, staff: bool, channel: bool) -> str | None:
    """Why a request cannot be made from this dialogue now, or None."""
    if not channel:
        return "not_channel_dialogue"
    if closed:
        return "thread_closed"
    if staff:
        return "already_staff_intake"
    if mode == "auto":
        return "assistant_leads"
    return None


# Server side.

def _locked(tenant, actor, case_id):
    """The case the actor may open, with its channel and conversation locked first (the core's order)."""
    from axon import views
    from axon.models import Channel, ChannelThread, Conversation
    case = views.accessible(tenant, actor).get(pk=case_id)
    thread = ChannelThread.objects.filter(tenant=tenant, conversation_id=case.conversation_id).first()
    if thread:
        Channel.objects.select_for_update().get(tenant=tenant, pk=thread.channel_id)
    chat = Conversation.objects.select_for_update(of=("self",)).select_related("version__profile").get(
        tenant=tenant, pk=case.conversation_id)
    case = views.accessible(tenant, actor).select_for_update(of=("self",)).get(pk=case_id)
    return case, chat, thread


def _web_refusal(tenant, actor, case, chat, staff):
    """Only a transferred, explicitly taken local web concierge case may be recorded by staff."""
    from nomad_guide import fixture_enabled,is_case_study
    from axon.models import Audit,Submission,Operation
    from axon.workflow import closed_at
    from handoff_context import party_fields
    if not is_case_study(tenant.slug,chat.version.profile.code,fixture=fixture_enabled()):
        return "not_channel_dialogue"
    if closed_at(chat) is not None:
        return "thread_closed"
    if staff:
        return "already_staff_intake"
    if (case.stage in ("requested","submitted") or Submission.objects.filter(tenant=tenant,case=case).exists()
            or Operation.objects.filter(tenant=tenant,case=case,kind="request").exists()):
        return "guest_request_exists"
    if chat.mode!="human" or chat.owner_id!=actor.pk or case.assignee_id!=actor.pk:
        return "web_owner_required"
    audit=Audit.objects.filter(tenant=tenant,topic="case.command",payload__case=str(case.pk))
    if not audit.filter(payload__handoff_reason__isnull=False).exists():
        return "web_handoff_required"
    if not (audit.filter(payload__availability__isnull=False).exists()
            or party_fields(chat.version.config["profile"],case.fields)):
        return "web_handoff_context_required"
    return None


def _state(tenant, actor, case, chat, thread) -> dict:
    from axon.workflow import closed_at
    from staff_intake import describe
    staff = describe(tenant, case)
    if thread:
        reason=refusal(mode=chat.mode, closed=closed_at(chat) is not None, staff=staff["staff"], channel=True)
    else:
        reason=_web_refusal(tenant,actor,case,chat,staff["staff"])
    return {"staff_record": staff, "allowed": reason is None, "reason": reason,
            "origin":"dialogue" if thread else "web_dialogue"}


def form(tenant, actor, case_id) -> dict:
    from axon import views
    from case_form import form_of
    from staff_intake import fields_of
    from axon.models import ChannelThread
    case = views.accessible(tenant, actor).select_related("conversation__version").get(pk=case_id)
    chat = case.conversation
    config = chat.version.config
    fields = fields_of(config, private=set(form_of(config)["private"]))
    thread = ChannelThread.objects.filter(tenant=tenant, conversation=chat).first()
    return {"case_id": case.pk, "case_number": case.number, "fields": fields,
            "facts": prefill(config["profile"]["fields"], case.fields), **_state(tenant, actor, case, chat, thread)}


def create(tenant, actor, case_id, data) -> dict:
    from axon.core.common import Conflict
    from axon.models import Audit, Message
    from axon.registry import turn_class
    from axon.workflow import guard_input_event
    from staff_intake import TOPIC, _replay, clean_facts, describe, signature
    request = parse(data)
    case, chat, thread = _locked(tenant, actor, case_id)
    origin="dialogue" if thread else "web_dialogue"
    sign = signature(actor.pk, {**data, "case": str(case.pk), "origin": origin})
    if _replay(tenant, actor, request["event"], sign, "created"):
        return {**describe(tenant, case), "case_number": case.number, "duplicate": True}
    reason = _state(tenant, actor, case, chat, thread)["reason"]
    if reason:
        raise Conflict(reason)
    guard_input_event(chat, request["event"])
    if Message.objects.filter(tenant=tenant, conversation=chat, event_id=request["event"] + "/system").exists():
        raise Conflict("event_collision")
    facts = clean_facts(chat.version.config["profile"]["fields"], request["facts"])
    Audit.objects.create(tenant=tenant, actor=actor, topic="case.command", payload={
        "case": str(case.pk), "case_number": case.number, "event": request["event"], "action": "staff_intake",
        "from": case.stage, "to": case.stage, "mode": chat.mode, "source": "channel", "chat": str(chat.pk),
        "origin": origin})
    Audit.objects.create(tenant=tenant, actor=actor, topic=TOPIC, payload={
        "kind": "created", "case": str(case.pk), "chat": str(chat.pk), "event": request["event"], "digest": sign,
        "revision": 1, "source": "channel", "facts": facts, "comment": request["comment"], "customer_new": False,
        "profile": chat.version.profile.code, "origin": origin})
    turn = turn_class(chat.version.config)(chat, actor, {"action": "staff_request", "event_id": request["event"]},
                                           case=case)
    turn.event_id, turn.action = request["event"], "staff_request"
    turn.message("system", message_text(case.number))
    return {**describe(tenant, case), "case_number": case.number}


def dialogue_request(request, data, tenant, case_id) -> dict:
    """GET: the prefilled form and whether a request can be made; POST: make it."""
    from django.core.exceptions import PermissionDenied
    from axon import views
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    if request.method == "GET":
        require(not request.GET, "query")
        return form(tenant, actor, case_id)
    return create(tenant, actor, case_id, data)
