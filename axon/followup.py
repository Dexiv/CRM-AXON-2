"""Web post-consent conversation. Only a fresh explicit guest command can cause a change."""
import os
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from architecture.profiles.validator import keys, require
from . import aftercare, aftercare_state, draft_comparison, workflow
from .confirmations import LockedCase
from .core import addressing, consultation, deadline, edit_values, post_intent, reply_style, voice41
from .core import request_replies
from .core.common import Conflict, digest
from .core.limits import MESSAGE_CHARS
from .models import Audit, Case, Message, Outbox, RequestReading
from .registry import turn_class
from . import continuity

RECEIVED = "intent.received"
DONE = "intent.read"
TTL = timedelta(minutes=5)
READ_LIMIT = timedelta(seconds=deadline.TURN_SECONDS)


@dataclass(frozen=True)
class PendingReading(workflow.Pending):
    # Server-only pointer. Never include an internal ID in the model input.
    estimate_origin: int | None = None
    pending_ids: tuple = ()

    def resolve(self):
        result=post_intent.resolve(self.turn_id, self.context, self.expires_at)
        result[3]["pending_ids"]=self.pending_ids
        if self.estimate_origin is not None:
            result[3]["estimate_origin"]=self.estimate_origin
        return result


def enabled(chat):
    return all(str(chat.tenant_id) in {v.strip() for v in os.getenv(k, "").split(",")}
               for k in ("AXON_MODEL_ORGS", "AXON_AFTERCARE_ORGS"))


def receipts(chat):
    return Outbox.objects.filter(tenant_id=chat.tenant_id, conversation=chat)


def readings(chat):
    return RequestReading.objects.filter(tenant_id=chat.tenant_id, conversation=chat).order_by("-pk")


def scope(chat):
    # Requests, corrections, human takeover and operation decisions can change
    # independently of the version of the customer-facing fields.
    rows = list(chat.cases.filter(tenant_id=chat.tenant_id).order_by("number")
                .values_list("number", "revision", "stage"))
    count = receipts(chat).exclude(topic__in=(RECEIVED, DONE)).count()
    return digest([str(chat.version_id), chat.mode, chat.epoch, rows, count])


def outcome(chat, row):
    return receipts(chat).filter(topic=DONE, event_key=f"reading/{row.pk}").values_list(
        "payload", flat=True).first()


def current(chat, row, now):
    return (chat.mode == "auto" and not chat.pending_input and not workflow.closed_at(chat)
            and timedelta(0) <= now-row.created_at < TTL and row.scope == scope(chat)
            and not readings(chat).filter(pk__gt=row.pk).exists())


def result(chat, row, answer, duplicate):
    valid = current(chat, row, timezone.now()) and enabled(chat)
    if valid and duplicate:
        source = answer.get("source", {})
        if source.get("kind") in ("service","both"):
            case = chat.cases.get(tenant_id=chat.tenant_id,pk=answer["case"])
            observed = continuity.current(chat,case)
            valid = (observed.payload["revision"] if observed else None)==source.get("observation")
        if source.get("kind") in ("draft", "compare"):
            case = chat.cases.select_for_update().get(tenant_id=chat.tenant_id, pk=answer["case"])
            pair = draft_comparison.pair(chat, case)
            valid = bool(pair and str(pair[1].pk) == source["draft_offer"])
        if source.get("kind") == "estimate":
            # A replay is not a fresh quote. Do not display a stale simulation.
            from .extensions.preview40 import estimate
            case = chat.cases.select_for_update().get(tenant_id=chat.tenant_id, pk=answer["case"])
            recalculated = estimate(chat, case, source["patch"])
            valid = bool(recalculated and all(recalculated[k] == source[k]
                         for k in ("version","digest","rate_id","total","currency")))
            if valid and source.get("recalled"):
                valid = bool(recent_preview(chat,case,before=row))
    return dict(mode=chat.mode, intent=answer["intent"], reply=answer["reply"] if valid or not duplicate else "",
                proposal=answer["proposal"] if valid else None, duplicate=duplicate)


def detail(chat, case=None):
    """Conversation-wide history is separate from individual case messages."""
    items = list(readings(chat)[:30])
    if not items:
        return {}
    payloads = dict(receipts(chat).filter(topic=DONE, event_key__in=[f"reading/{r.pk}" for r in items])
                    .values_list("event_key","payload"))
    history = []
    proposal = None
    for r in items:
        reply = payloads.get(f"reading/{r.pk}")
        if not reply:
            # Keep interrupted and superseded messages visible even if no
            # interpretation can safely be committed any more.
            history.append(dict(event_id=r.event_id, text=r.body, reply=None, case_id=None,
                                created_at=r.created_at, status="unprocessed"))
            continue
        if case and reply["case"] not in (None,str(case.pk)):
            continue
        history.append(dict(event_id=r.event_id, text=r.body, reply=reply["reply"],
                            case_id=reply["case"], created_at=r.created_at))
        if r == items[0] and reply["proposal"] and current(chat,r,timezone.now()) and enabled(chat):
            proposal = reply["proposal"]
    return dict(followup=list(reversed(history)), proposal=proposal)


def recent_preview(chat, case, *, before=None):
    """Only the original, unexpired simulation can supply a read-only comparison."""
    rows=readings(chat)
    if before:
        rows=rows.filter(pk__lt=before.pk)
    now=timezone.now()
    fingerprint=scope(chat)
    for item in rows[:5]:
        if item.scope!=fingerprint or not timedelta(0)<=now-item.created_at<TTL:
            break
        prior=outcome(chat,item) or {}
        source=prior.get("source") or {}
        if (prior.get("case")!=str(case.pk) or prior.get("proposal") or prior.get("resume")
                or source.get("case")!=str(case.pk)):
            break
        if prior.get("intent")=="estimate" and source.get("kind")=="estimate":
            return source
        if source.get("declined") or prior.get("intent")!="consult" or not (source.get("kind") in (
                "total","terms","discount","budget") or source.get("recalled")):
            break
    return None


def packet(chat, candidates, text, selected, previous):
    turn = turn_class(chat.version.config)(chat, None, case=candidates[0])
    hidden = turn.hidden | turn.private_inputs()
    fields = [{k:spec[k] for k in ("id","type","title","min","max","max_length","values","codes","integer_list")
               if k in spec} for spec in turn.profile["fields"] if spec["id"] not in hidden]
    public = {f["id"] for f in fields}
    boundaries = turn.date_boundaries() if hasattr(turn, "date_boundaries") else {}
    if boundaries.keys() <= public:
        for spec in fields:
            if spec["id"] in boundaries and spec["type"] == "date":
                spec["boundary"] = boundaries[spec["id"]]
    cases = [dict(number=c.number, facts={k:v for k,v in c.fields.items() if k in public})
             for c in candidates]
    states = {c.pk: aftercare_state.disposition(c) for c in candidates
              if not selected or c.pk == selected.pk}
    show_states = any(state != "current" for state in states.values())
    numbers = {c.pk: c.number for c in candidates if c.pk in states}
    for case, public_case in zip(candidates, cases, strict=True):
        if selected and case.pk != selected.pk:
            public_case["facts"]={}
            continue
        if show_states:
            public_case["request_state"] = states[case.pk]
            if states[case.pk] == "replaced" and case.successor in numbers:
                public_case["replaced_by"] = numbers[case.successor]
        child = linked_child(chat, case)
        if child:
            public_case["draft_number"] = child.number
            # Only structured public differences. Do not copy prices, customer
            # details, internal identifiers, free text or the original messages.
            public_case["draft_changes"] = {
                f["id"]: child.fields[f["id"]] for f in fields
                if f["type"] in ("date","number","boolean") and f["id"] in child.fields
                and child.fields[f["id"]] != public_case["facts"].get(f["id"])}
            if not previous and (selected is None or selected.pk == case.pk):
                topic = recent_amount_topic(chat, case)
                if topic:
                    public_case["last_amount_topic"] = topic
    guides = consultation.topics(chat.version.config.get("assistant", {}), public)
    last = readings(chat).first()
    language = getattr(chat, "reply_language", None)
    outside = False
    if last and current(chat,last,timezone.now()):
        last_answer = outcome(chat,last) or {}
        language = last_answer.get("language")
        outside = ((last_answer.get("source") or {}).get("kind")=="privacy"
                   or last_answer.get("reason")=="private_input")
    focus=selected or (candidates[0] if len(candidates)==1 else None)
    recall=last and not previous and focus and recent_preview(chat,focus)
    return dict(text=text, fields=fields, cases=cases, today=timezone.localdate().isoformat(),
                addressing=addressing.state(chat),
                **({"outside_chat":True} if outside else {}),
                **({"recent_preview":focus.number} if recall else {}),
                **({"continuity":continuity.options(chat)} if continuity.policy(chat) else {}),
                **({"last_language":language} if language in ("ru","en","ky") else {}),
                **({"help_offered":True} if offered_help(chat,selected) else {}),
                **({"guides": guides} if guides else {}),
                selected=selected.number if selected else None, previous=previous)


def recent_amount_topic(chat, case):
    """One expiring hint for questions, never a target or evidence of an edit."""
    row = readings(chat).first()
    if row and current(chat,row,timezone.now()):
        answer = outcome(chat,row) or {}
        source = answer.get("source", {})
        if (answer.get("intent") == "consult" and answer.get("reason") == "interpreted"
                and source.get("case") == str(case.pk)
                and source.get("kind") in ("total","compare","draft")):
            return source["kind"]


def linked_child(chat, case):
    """Routing hint only. Never authorize a write or use this to quote an amount."""
    link = aftercare_state.last(case)
    if link and link.state == "draft" and link.replacement_id:
        return chat.cases.filter(tenant_id=chat.tenant_id, pk=link.replacement_id).first()


def offered_help(chat, selected, *, before=None):
    """Offer belongs only to the immediately preceding turn in this exact scope."""
    rows = readings(chat)
    if before is not None:
        rows = rows.filter(pk__lt=before.pk)
    row = rows.first()
    if (not row or not timedelta(0) <= timezone.now()-row.created_at < TTL
            or row.scope != scope(chat)):
        return False
    answer = outcome(chat,row) or {}
    if (answer.get("help_offered") is not True or
            answer.get("case") != (str(selected.pk) if selected else None)):
        return False
    return ((answer.get("intent")=="consult" and answer.get("source",{}).get("kind")=="unverified")
            or (answer.get("intent")=="clarify" and answer.get("reason")=="output_limit"))


def single_request(chat):
    # A selected request is not necessarily the only request. Include drafts.
    rows = aftercare_state.with_lifecycle(chat.cases.filter(tenant_id=chat.tenant_id))
    return sum(aftercare_state.disposition(c) not in ("replaced", "withdrawn", "rejected")
               for c in rows) == 1


def consult(chat, decision, candidates, selected):
    """Resolve a typed reference locally. No model text or amount can be rendered."""
    kind, _, ref = decision.reference.partition(":")
    lang, _, tone = (decision.voice or "ru").partition(":")
    if kind in ("discount","budget"):
        from .core.price_dialogue import REPLIES
        case=next((c for c in candidates if str(c.number)==ref),None)
        if case and (not selected or selected.pk==case.pk):
            return REPLIES[kind][lang], dict(kind=kind,case=str(case.pk))
    if kind=="privacy":
        from .core.chat_privacy import REPLIES
        return REPLIES[lang],dict(kind="privacy")
    if kind in continuity.options(chat):
        case = next((c for c in candidates if str(c.number)==ref), None)
        if case and (not selected or selected.pk==case.pk):
            return continuity.answer(chat,case,kind,lang,single=single_request(chat))
    if kind == "guide":
        guide = consultation.resolve(chat.version.config.get("assistant", {}), ref.replace(":", "@"))
        if guide:
            key, lang, reply = guide
            return reply, dict(kind=kind, key=key, language=lang, version=str(chat.version_id))
    if kind in ("total", "terms", "draft", "compare"):
        case = next((c for c in candidates if str(c.number) == ref), None)
        if case and (not selected or selected.pk == case.pk):
            request = LockedCase(chat.tenant, case.pk).request
            if request and request.offer_id:
                offer = request.offer
                proof = offer.evidence
                item = proof.get("item") or {}
                if (offer.case_id == case.pk and offer.tenant_id == chat.tenant_id
                        and proof.get("source") and proof.get("digest") and proof.get("version")
                        and item.get("total") == str(offer.total) and item.get("terms")):
                    prefix = "Демо. " if proof["source"] == "fixture" else ""
                    if kind in ("draft", "compare"):
                        return comparison(chat, case, offer, kind, lang, tone == "brief")
                    if kind == "total":
                        brief = tone=="brief" or (lang=="ru" and not linked_child(chat,case))
                        reply = voice41.price(kind, lang, brief, case.number, offer.total,
                                              offer.currency, demo=bool(prefix),single=single_request(chat))
                    else:
                        terms=item["terms"].rstrip(".")
                        # Only the framing is localized. Quote the approved
                        # original verbatim until a business supplies translations.
                        reply = {"ru":f"{prefix}По заявке №{case.number} — {terms}.",
                                 "en":f"{'Demo. ' if prefix else ''}Request #{case.number}, original terms: “{terms}”.",
                                 "ky":f"{prefix}№{case.number} өтүнмөнүн баштапкы шарттары — «{terms}»."}[lang]
                        if single_request(chat):
                            reply={"ru":f"{prefix}По вашей заявке — {terms}.",
                                   "en":f"{'Demo. ' if prefix else ''}Your original terms: “{terms}”.",
                                   "ky":f"{prefix}Өтүнмөңүздүн баштапкы шарттары — «{terms}»."}[lang]
                    return reply, dict(kind=kind, offer=str(offer.pk), case=str(case.pk), version=proof["version"])
    if kind == "cancel_terms":
        return reply_style.cancellation(ref), dict(kind="unverified", topic=kind)
    return reply_style.unknown(ref if kind=="missing" else lang+":brief"), dict(kind="unverified", topic=kind)


def comparison(chat, case, original, kind, lang, brief):
    pair = draft_comparison.pair(chat, case)
    if not pair or pair[1].currency != original.currency:
        return ({"ru":"Для сравнения нужен актуальный расчёт по черновику.",
                 "ky":"Салыштыруу үчүн долбоордогу сумманы кайра эсептеш керек.",
                 "en":"I need a current draft price to compare the two."}[lang],
                dict(kind="unverified", topic=kind, case=str(case.pk)))
    child, draft = pair
    demo = "fixture" in (original.evidence["source"], draft.evidence["source"])
    reply = voice41.price(kind, lang, brief, case.number, original.total, original.currency,
                          child=child.number, revised=draft.total, demo=demo)
    return reply, dict(kind=kind, case=str(case.pk), offer=str(original.pk),
            version=original.evidence["version"], draft_case=str(child.pk), draft_offer=str(draft.pk),
            draft_version=draft.evidence["version"])


def preview(chat, decision, candidates, selected):
    from .extensions.preview40 import estimate
    target = next((c for c in candidates if c.number == decision.target), None)
    lang, _, tone = (decision.voice or "ru").partition(":")
    if not target or selected and target.pk != selected.pk:
        return reply_style.unknown(lang+":brief"), dict(kind="unverified", topic="estimate")
    proof = estimate(chat, target, decision.patch)
    if not proof:
        return ({"ru":"Пока не могу точно рассчитать стоимость этого варианта.",
                 "ky":"Азырынча бул варианттын баасын так эсептей албайм.",
                 "en":"I can’t confirm a price for that option yet."}[lang],
                dict(kind="unverified", topic="estimate", case=str(target.pk)))
    labels = {s["id"]:s["title"] for s in chat.version.config["profile"]["fields"]}
    edits = [(labels[k],v) for k,v in decision.patch.items()]
    reply = voice41.price("estimate", lang, tone=="brief", target.number, proof["total"],
                          proof["currency"], delta=proof["difference"], edits=edits, demo=proof["simulation"],
                          single=single_request(chat))
    return reply, dict(proof, patch=decision.patch)


def recall_price(chat,row,decision,candidates,selected):
    """No new proposal or amount from text. Recompute under today's active policy."""
    number=decision.reference.partition(":")[2]
    target=next((c for c in candidates if str(c.number)==number),None)
    previous=target and (not selected or selected.pk==target.pk) and recent_preview(chat,target,before=row)
    if previous:
        query=replace(decision,intent="estimate",target=target.number,patch=previous["patch"])
        reply,proof=preview(chat,query,candidates,selected)
        if proof["kind"]=="estimate" and all(previous[k]==proof[k] for k in (
                "offer","version","digest","rate_id","total","difference","currency","patch")):
            return reply,dict(proof,recalled=True)
    lang=decision.voice.partition(":")[0] or "ru"
    return ({"ru":"Прежний расчёт уже не могу подтвердить. Какой вариант проверить заново?",
             "en":"I can’t verify the earlier estimate. Which option should I check again?",
             "ky":"Мурунку эсепти ырастай албайм. Кайсы вариантты кайра текшерейин?"}[lang],
            dict(kind="unverified",topic="preview"))


def propose(chat, decision, candidates, selected):
    target = next((c for c in candidates if c.number == decision.target), None)
    if not target or selected and target.pk != selected.pk:
        return None
    locked = LockedCase(chat.tenant, target.pk)
    if not locked.request:
        return None
    if decision.intent == "change":
        if any(o.state == "succeeded" for o in locked.confirmations):
            return None
        # Run the adapter's normal pure projection on the original public facts.
        turn = turn_class(chat.version.config)(chat, None, case=target)
        turn.state = turn.restore()
        try:
            turn.validate_replacement(decision.patch)
        except ValueError:
            return None
    latest = aftercare_state.last(target)
    if decision.intent == "withdraw" and (not latest or latest.state != "pending"):
        return None
    return dict(id=str(uuid4()), case_id=str(target.pk), case_number=target.number,
                action="withdraw_request" if decision.intent == "withdraw" else "request_"+decision.intent,
                fields=decision.patch,
                offer_id=str(locked.request.offer_id), expected_revision=latest.revision if latest else 0)


def preceding(chat, row, now):
    last=readings(chat).filter(pk__lt=row.pk).first()
    if last and last.scope==row.scope and timedelta(0)<=now-last.created_at<TTL:
        return outcome(chat,last) or {}
    return {}


def complete(chat, row, candidates, selected, resolved):
    now = timezone.now()
    if (not current(chat,row,now) or resolved[0] != str(row.event_id) or not enabled(chat)):
        raise Conflict("stale_interpretation")
    decision = resolved[1]
    pending_ids=resolved[3].get("pending_ids",())
    if pending_ids and readings(chat).filter(
            pk__in=pending_ids,pk__lt=row.pk,scope=row.scope,
            created_at__gt=now-TTL,created_at__lte=now).count()!=len(pending_ids):
        # A late decision cannot resurrect an expired instruction. An
        # unrelated informational answer may stand, without continuation.
        pending_ids=()
        if decision.intent in ("change","cancel","estimate","withdraw"):
            decision=post_intent.Reading("clarify","expired_context",voice=decision.voice)
        elif decision.intent=="consult":
            decision=replace(decision,resume=False)
    if now-row.created_at >= READ_LIMIT:
        decision = post_intent.Reading("staff", "interpretation_timeout")
    # Recheck the reserved text under the conversation lock. An interpretation
    # is never authority to substitute a different request for a marked one.
    if decision.intent in ("change", "cancel", "estimate", "withdraw", "consult"):
        kind, _, ref = decision.reference.partition(":")
        choices = edit_values.eligible([str(c.number) for c in candidates],
                                      selected.number if selected else None, row.body,
                                      resolved[3].get("continuation"))
        if decision.intent != "consult":
            allowed = type(decision.target) is int and str(decision.target) in choices
        elif kind in ("total", "terms", "service", "again", "both", "budget", "discount", "preview", "keep_total", "status"):
            allowed = ref in choices
        elif kind in ("compare", "draft"):
            parent = next((c for c in candidates if str(c.number) == ref), None)
            child = parent and (not selected or selected.pk == parent.pk) and linked_child(chat, parent)
            allowed = child and edit_values.eligible([ref, str(child.number)], None, row.body, None)
        else:
            allowed = True
        if not allowed:
            decision = post_intent.Reading("clarify", "case_scope", voice=decision.voice)
    intent, proposal, reason = decision.intent, None, decision.reason
    if reason == "address_uncertain":
        chat.preferred_name = ""
        chat.save(update_fields=["preferred_name"])
    lang, _, tone = (decision.voice or "ru").partition(":")
    if intent=="accept_help":
        if offered_help(chat,selected,before=row):
            intent = "staff"
        else:
            intent, reason = "keep", "expired_help"
    # Re-read the scoped server snapshot even if the model selected an old amount.
    state_source = None
    number = None
    if intent in ("change", "cancel", "estimate"):
        number = str(decision.target)
    elif intent == "consult" and kind in (
            "total", "terms", "service", "both", "budget", "discount", "preview",
            "keep_total", "status", "compare", "draft"):
        number = ref
    if number is not None:
        case = next((c for c in candidates if str(c.number) == number), None)
        if case:
            state = aftercare_state.disposition(case)
            if state != "current" or (intent == "consult" and kind == "status"):
                state_source = dict(kind="request_state", state=state, case=str(case.pk))
                if intent != "consult":
                    intent, reason = "clarify", "unavailable"
    if intent == "keep":
        # A generic acknowledgement can sound like a completed withdrawal.
        pending = [c for c in candidates if (not selected or selected.pk == c.pk)
                   and aftercare_state.disposition(c) in ("cancel_pending", "change_pending")]
        if len(pending) == 1 and (selected or all(
                c.pk in (pending[0].pk, pending[0].successor) for c in candidates)):
            state_source = dict(kind="request_state", state=aftercare_state.disposition(pending[0]),
                                case=str(pending[0].pk))
    if intent in ("change","cancel","withdraw"):
        target = next((c for c in candidates if c.number == decision.target), None)
        if target and intent != "withdraw" and any(aftercare_state.restrictions(target)):
            reason = "unavailable"
        else:
            proposal = propose(chat, decision, candidates, selected)
        if not proposal:
            intent = "clarify"
            if reason != "unavailable":
                reason = "invalid_patch"
    checks = post_intent.diagnostics(resolved[3].get("checks", []))
    source = None
    if state_source:
        source = state_source
        reply = request_replies.describe(source["state"], lang)
    elif intent in addressing.INTENTS:
        reply=addressing.respond(chat,row.body,intent,decision.reference,event=row.event_id)
        lang=intent.split("_")[1]
    elif intent == "estimate":
        reply, source = preview(chat, decision, candidates, selected)
    elif intent == "consult":
        if decision.reference.startswith("preview:"):
            reply, source = recall_price(chat,row,decision,candidates,selected)
        elif decision.reference.startswith("keep_total:"):
            ref=decision.reference.partition(":")[2]
            reply,source=consult(chat,replace(decision,reference="total:"+ref),candidates,selected)
            source["declined"]=True
            if source["kind"]=="total" and reason=="interpreted" and tone!="brief":
                reply={"ru":"Хорошо, оставляем всё как было. ", "en":"Of course, we’ll keep it as it is. ",
                       "ky":"Макул, өзгөртпөйбүз. "}[lang]+reply
        else:
            reply, source = consult(chat, decision, candidates, selected)
        if source.get("kind")=="privacy" and (preceding(chat,row,now).get("source") or {}).get("kind")=="privacy":
            from .core.chat_privacy import FOLLOWUP
            reply=FOLLOWUP[lang]
        if (source["kind"] in ("terms","total") and resolved[3].get("continuation")
                and not decision.resume and reason=="interpreted" and tone!="brief"):
            reply = {"ru":"Хорошо, оставляем всё как есть. ", "en":"Okay, let’s leave it as it is. ",
                     "ky":"Макул, баарын ошол бойдон калтырабыз. "}[lang] + reply
    elif intent == "staff":
        # Handoff is a conversation-level event. The anchor does not bind
        # the customer's message to a business operation on that case.
        turn = turn_class(chat.version.config)(chat, None, dict(action="handoff", event_id=str(uuid4())),
                                              case=selected or candidates[0])
        turn.manual_reason = "human_requested" if decision.reason == "interpreted" else decision.reason
        turn.trace["reading_event"] = str(row.event_id)
        turn.run()
        reply = {"ru":"Вопрос в очереди у коллег. Ответ можно будет увидеть в этом чате.",
                 "ky":"Сурооңуз кезекке коюлду. Жоопту ушул чаттан көрө аласыз.",
                 "en":"Your request is in the team’s queue. You can check for a reply here."}[lang]
    elif intent=="pause":
        reply={"ru":"Конечно, не спешите.", "en":"Of course, take your time.",
               "ky":"Албетте, шашпаңыз."}[lang]
    elif intent == "keep":
        reply = ({"ru":"Пожалуйста!", "en":"You’re welcome!", "ky":"Ар дайым жардам берүүгө даярмын!"}
                 if tone=="thanks" else {"ru":"Хорошо.", "en":"Okay.", "ky":"Макул."})[lang]
        if reason=="interpreted" and resolved[3].get("continuation") and tone!="thanks":
            reply={"ru":"Хорошо, оставляем всё как есть.", "en":"Okay, we’ll leave it as it is.",
                   "ky":"Макул, баарын ошол бойдон калтырабыз."}[lang]
        elif reason=="interpreted" and tone!="thanks":
            prior=preceding(chat,row,now)
            previous=prior.get("proposal") or {}
            source_case=(prior.get("source") or {}).get("case")
            declined_estimate=(prior.get("source") or {}).get("kind")=="estimate" and (
                source_case==str(selected.pk) if selected else len(candidates)==1 and source_case==str(candidates[0].pk))
            if declined_estimate or previous and (not selected or previous["case_id"]==str(selected.pk)):
                reply={"ru":"Хорошо, заявку оставляем без изменений.",
                       "en":"Okay, we’ll leave your request as it is.",
                       "ky":"Макул, өтүнмөнү өзгөртпөйбүз."}[lang]
        if reason=="expired_help":
            reply = {"ru":"Если нужна помощь коллеги, скажите, и я подключу его к чату.",
                     "ky":"Кызматкердин жардамы керек болсо, айтыңыз.",
                     "en":"Let me know if you’d like to speak to a colleague."}[lang]
    elif intent == "clarify":
        date_label = next((f["title"] for f in chat.version.config["profile"]["fields"]
                           if f["id"] == decision.clarify_date and f["type"] == "date"), None)
        if reason == "disagreement" and date_label:
            reply = voice41.date_question(lang, date_label)
        elif reason == "withdrawal_conflict":
            reply={"ru":"Оставим заявку как есть или вы хотите что-то изменить?",
                   "en":"Should we keep the original request or would you like a change?",
                   "ky":"Өтүнмөнү ошол бойдон калтырабызбы же өзгөртөсүзбү?"}[lang]
        elif reason == "output_limit":
            reply = {"ru":"Не получилось обработать сообщение. Попробуйте отправить его ещё раз. Если хотите, могу подключить коллегу.",
                     "en":"I couldn’t process that message. Please send it again. I can also bring a colleague into this chat.",
                     "ky":"Билдирүүңүздү иштете алган жокмун. Кайра жөнөтүп көрүңүз. Кааласаңыз, кесиптешимди чакыра алам."}[lang]
        elif reason == "expired_context":
            reply={"ru":"Прошло несколько минут. Напомните, пожалуйста, что нужно сделать и по какой заявке?",
                   "ky":"Кайсы өтүнмө боюнча эмне кылыш керек экенин эске салып коёсузбу?",
                   "en":"It’s been a few minutes. Which request did you mean, and what would you like to do?"}[lang]
        elif decision.estimate_only and not selected and reason=="interpreted":
            reply={"ru":"Для какой заявки посчитать стоимость?",
                   "ky":"Кайсы өтүнмө боюнча баасын эсептейин?",
                   "en":"Which request should I use for the estimate?"}[lang]
        elif reason == "estimate_quantity":
            reply = {"ru":"На какое итоговое количество сделать расчёт?",
                     "en":"What final quantity should I use for the estimate?",
                     "ky":"Эсептөө үчүн жалпы санын тактап коёсузбу?"}[lang]
        elif reason == "unavailable":
            reply = {"ru":f"Для заявки №{decision.target} новое действие недоступно. Проверьте историю обращений.",
                     "en":f"Request #{decision.target} can’t be changed right now. Please check its history.",
                     "ky":f"№{decision.target} өтүнмөнү азыр өзгөртүү мүмкүн эмес. Тарыхын текшериңиз."}[lang]
            if single_request(chat):
                reply={"ru":"Сейчас эту заявку нельзя изменить. Проверьте её статус.",
                       "en":"This request can’t be changed right now. Please check its status.",
                       "ky":"Азыр бул өтүнмөнү өзгөртүү мүмкүн эмес. Абалын текшериңиз."}[lang]
        elif reason == "case_scope":
            reply = {"ru":"Не удалось определить заявку. Опишите, пожалуйста, о каком обращении в этом чате речь.",
                     "en":"Which request from this chat do you mean? A short description is enough.",
                     "ky":"Бул чаттагы кайсы өтүнмө тууралуу айтып жатасыз? Кыскача сүрөттөп бериңизчи."}[lang]
            if single_request(chat):
                reply={"ru":"Могу помочь только с обращением из этого чата. Что хотите уточнить?",
                       "en":"I can only help with a request from this chat. What would you like to check?",
                       "ky":"Ушул чаттагы өтүнмө боюнча гана жардам бере алам. Эмнени тактагыңыз келет?"}[lang]
        elif reason == "invalid_patch":
            reply = {"ru":"Не удалось проверить новые параметры. Что именно нужно изменить?",
                     "en":"I couldn’t verify the new details. What would you like to change?",
                     "ky":"Жаңы маалыматтарды текшере алган жокмун. Эмнени өзгөрткүңүз келет?"}[lang]
        elif reason == "private_input":
            reply = "Напишите, пожалуйста, что нужно сделать, без контактных данных."
        elif checks and checks[-1]["code"] in ("numeric_conflict", "partial_number",
                                               "invalid_quantity", "operation_mismatch"):
            reply = {"ru":"Сколько должно получиться в итоге?", "ky":"Жалпы канча болушу керек?",
                     "en":"What should the new total be?"}[lang]
        elif not selected and len(candidates)>1 and len(edit_values.eligible(
                [str(c.number) for c in candidates], None, row.body, resolved[3].get("continuation"))) == 1:
            reply = {"ru":"Какое изменение нужно внести в указанную заявку?",
                     "en":"What would you like to change in that request?",
                     "ky":"Бул өтүнмөдө эмнени өзгөрткүңүз келет?"}[lang]
        elif not selected and len(candidates)>1:
            reply = {"ru":"О какой заявке речь? Достаточно коротко описать её.",
                     "ky":"Кайсы өтүнмө тууралуу айтып жатасыз? Кыскача сүрөттөп бериңизчи.",
                     "en":"Which request do you mean? A short description is enough."}[lang]
        else:
            reply = {"ru":"Что вы хотите изменить в заявке?", "ky":"Өтүнмөдө эмнени өзгөрткүңүз келет?",
                     "en":"What would you like to change in the request?"}[lang]
    else:
        number = proposal["case_number"]
        if intent == "withdraw":
            one_request = all(c.pk in (target.pk, target.successor) for c in candidates)
            reply = request_replies.withdraw(aftercare_state.disposition(target), lang,
                                             None if one_request else number)
        elif intent == "cancel":
            reply = {"ru":f"Отправить запрос на отмену заявки №{number}?",
                     "ky":f"№{number} өтүнмөнү жокко чыгарууга суроо жөнөтөйүнбү?",
                     "en":f"Should I request cancellation of request #{number}?"}[lang]
            if single_request(chat):
                reply={"ru":"Отправить запрос на отмену вашей заявки?",
                       "en":"Should I submit a cancellation request?",
                       "ky":"Өтүнмөңүздү жокко чыгарууга суроо жөнөтөйүнбү?"}[lang]
        else:
            labels = {s["id"]:s["title"] for s in chat.version.config["profile"]["fields"]}
            pairs = [(labels[k],v) for k,v in decision.patch.items()]
            parts = [voice41.details(lang,[pair]) for pair in pairs]
            edits = ("".join(parts) if all(parts) else
                     " " + ", ".join(f"{k} → {v}" for k,v in pairs) + ".")
            reply = {"ru":f"{edits.strip()} Пересчитать стоимость по заявке №{number}?",
                     "ky":f"Сунушум ушундай.{edits} №{number} өтүнмөнүн баасын кайра эсептейинби?",
                     "en":f"Here’s the proposed change.{edits} Shall I recalculate the price for request #{number}?"}[lang]
            # Confirm the next actual operation (draft creation) after
            # an identical preview. Its previous rate is not a commitment.
            previous=preceding(chat,row,now).get("source") or {}
            if (previous.get("kind")=="estimate" and previous.get("case")==proposal["case_id"]
                    and previous.get("offer")==proposal["offer_id"] and previous.get("patch")==decision.patch):
                reply={"ru":f"{edits.strip()} Подготовить новый расчёт для заявки №{number}?",
                       "en":f"{edits.strip()} Shall I prepare a draft for request #{number}?",
                       "ky":f"{edits.strip()} №{number} өтүнмө үчүн долбоор даярдайынбы?"}[lang]
            if single_request(chat):
                reply=edits.strip()+" "+{"ru":"Пересчитать стоимость с этими изменениями?",
                      "en":"Shall I recalculate the price with these changes?",
                      "ky":"Ушул өзгөртүүлөр менен бааны кайра эсептейинби?"}[lang]
    case_id = proposal["case_id"] if proposal else str(selected.pk) if selected else None
    if reason=="estimate_quantity":
        case_id=next((str(c.pk) for c in candidates if c.number==decision.target),None)
    if source and "case" in source:
        case_id = source["case"]
    language = lang
    if source and source.get("language") in ("ru","en","ky"):
        language = source["language"]
    elif source and source["kind"]=="unverified" and decision.reference.startswith(("missing:","cancel_terms:")):
        language = decision.reference.split(":")[1]
    answer = dict(intent=intent, proposal=proposal, reply=reply, case=case_id, reason=reason,language=language)
    if pending_ids and (intent=="pause" or (intent=="consult" and decision.resume)):
        answer["pending_ids"]=list(pending_ids)
    if intent=="clarify" and reason in ("interpreted","disagreement","invalid_reading","estimate_quantity"):
        if resolved[3].get("estimate_origin") is not None:
            answer["estimate_origin"]=resolved[3]["estimate_origin"]
        elif reason=="estimate_quantity" or decision.estimate_only:
            answer["estimate_origin"]=row.pk
    if intent=="clarify" and reason=="output_limit":
        answer["help_offered"] = True
    if source:
        answer.update(source=source, resume=decision.resume)
        if intent=="consult" and source["kind"]=="unverified" and reply_style.offers_help(decision.reference):
            answer["help_offered"] = True
    Outbox.objects.create(tenant=chat.tenant, conversation=chat, epoch=chat.epoch, topic=DONE,
                          event_key=f"reading/{row.pk}", payload=answer)
    Audit.objects.create(tenant=chat.tenant, topic=DONE, payload=dict(event=str(row.event_id),
                         case=case_id, intent=intent, reason=reason, calls=len(resolved[3]["calls"]),
                         checks=checks, language=language, help_offered=answer.get("help_offered",False),
                         help_accepted=intent=="staff" and decision.intent=="accept_help",
                         **({"source": source, "resume": decision.resume} if source else {})))
    return result(chat,row,answer,False)


def clarification(chat, selected, candidates):
    """Carry at most two contiguous, unresolved, screened customer turns."""
    turns = []
    pending_ids=[]
    original_selection = selected
    fingerprint = scope(chat)
    rows=list(readings(chat)[:5])
    if rows:
        last=outcome(chat,rows[0]) or {}
        carry=last.get("pending_ids",[])
        if carry:
            # Jump to at most two pending inputs, never to a chain of
            # intervening questions. IDs are scoped and stay on the server.
            if (len(carry)>2 or rows[0].scope!=fingerprint or
                    not timedelta(0)<=timezone.now()-rows[0].created_at<TTL):
                return None,original_selection,None,()
            rows=list(readings(chat).filter(pk__in=carry,pk__lt=rows[0].pk))
            if len(rows)!=len(carry):
                return None,original_selection,None,()
    for row in rows:
        if not timedelta(0) <= timezone.now()-row.created_at < TTL or row.scope != fingerprint:
            break
        prior = outcome(chat,row)
        # A confirmed pause or aside is transparent. Never inherit its numbers,
        # selection or wording. Each original command keeps its own expiry.
        if prior and ((prior["intent"] == "consult" and prior.get("resume"))
                      or (prior["intent"]=="pause" and prior["reason"]=="interpreted")):
            continue
        if not prior or prior["intent"] != "clarify" or prior["reason"] not in (
                "interpreted", "disagreement", "invalid_reading", "estimate_quantity"):
            break
        origin = prior.get("estimate_origin")
        if origin is not None:
            # Keep the original hypothetical request, even when two short
            # follow-ups would otherwise evict it. Never renew its expiry.
            start = row if origin==row.pk else readings(chat).filter(pk=origin,pk__lt=row.pk).first()
            if (not start or start.scope!=fingerprint or
                    not timedelta(0)<=timezone.now()-start.created_at<TTL):
                return None,original_selection,None,()
            initial=prior if start==row else outcome(chat,start)
            if (not initial or initial.get("estimate_origin")!=origin or
                    initial.get("case") not in (None,prior["case"])):
                return None,original_selection,None,()
        if prior["case"]:
            if selected is not None and prior["case"] != str(selected.pk):
                break
            if not turns and selected is None:
                selected = next((c for c in candidates if str(c.pk) == prior["case"]), None)
            if selected is None:
                break
        if origin is not None:
            return start.body,selected,origin,(start.pk,)
        turns.insert(0, row.body)
        pending_ids.append(row.pk)
        if len(turns) == 2:
            break
    return "\n".join(turns) or None, selected, None, tuple(pending_ids)


def read(chat, data, rows, selector, resolved):
    event = workflow.canonical_id(data.get("event_id"))
    key, signature = f"{chat.pk}/{event}", digest([RECEIVED, data])
    prior = receipts(chat).filter(event_key=key).first()
    if prior:
        if prior.topic != RECEIVED:
            return None
        if prior.payload["digest"] != signature:
            raise Conflict("event_collision")
        row = readings(chat).get(event_id=event)
        answer = outcome(chat,row)
        if answer:
            return result(chat,row,answer,True)
        if resolved is None:
            if timezone.now()-row.created_at < READ_LIMIT:
                raise Conflict("interpretation_pending")
            # Interrupted process. Reconcile once under the chat lock, without
            # another model call or an inferred operation.
            resolved = (event, post_intent.Reading("staff","interpretation_timeout"), None, {"calls":[]})
    elif resolved is not None or not enabled(chat) or chat.mode != "auto" or workflow.closed_at(chat):
        return None
    cases = list(aftercare_state.with_lifecycle(rows.select_for_update()).order_by("number"))
    candidates = [c for c in cases if c.stage == "requested"]
    # Abandoned drafts are immutable history, not a second open conversation.
    count = sum(c.stage == "requested" or c.previous_change not in ("withdrawn", "rejected")
                for c in cases)
    mixed = selector is None and len(candidates) != count
    if not candidates or mixed and not (
            count == 2 and len(candidates) == 1 and linked_child(chat,candidates[0])):
        if prior:
            raise Conflict("stale_interpretation")
        return None
    selected = None
    if selector is not None:
        selected = rows.get(pk=workflow.canonical_id(selector))
        if selected.stage != "requested":
            return None
    if prior:
        # The reservation binds the selection, including an inherited clarification.
        if prior.payload.get("selected"):
            selected = rows.get(pk=prior.payload["selected"])
        return complete(chat, row, candidates, selected, resolved)
    keys(data, {"event_id","text","action"} | ({"case_id"} & data.keys()), "message")
    text = data["text"]
    require(type(text) is str and text.strip() and len(text)<=MESSAGE_CHARS,"text")
    if chat.pending_input:
        raise Conflict("interpretation_pending")
    if Message.objects.filter(tenant=chat.tenant, conversation=chat, event_id=event+"/client").exists():
        raise Conflict("event_collision")
    # The conversation lock serializes the rolling window. Replays were handled above.
    if continuity.policy(chat) and readings(chat).filter(
            created_at__gt=timezone.now()-timedelta(minutes=1)).count()>=15:
        raise continuity.RateLimited
    previous, selected, estimate_origin, pending_ids = clarification(chat, selected, candidates)
    context = packet(chat,candidates,text,selected,previous)
    if previous and pending_ids:
        days={timezone.localdate(t).isoformat() for t in
              readings(chat).filter(pk__in=pending_ids).values_list("created_at",flat=True)}
        if len(days)==1:
            context["previous_today"]=days.pop()
    if estimate_origin is not None:
        context["estimate_only"] = True
    RequestReading.objects.create(tenant=chat.tenant, conversation=chat, event_id=event,
                                  scope=scope(chat), body=text)
    Outbox.objects.create(tenant=chat.tenant, conversation=chat, epoch=chat.epoch,
                          topic=RECEIVED, event_key=key, payload={"digest":signature,
                          "selected":str(selected.pk) if selected else None})
    return PendingReading(event, text, context, expires_at=deadline.monotonic()+deadline.TURN_SECONDS,
                          estimate_origin=estimate_origin,pending_ids=pending_ids)


def confirm(chat, actor, data, thread):
    if actor or thread:
        raise PermissionDenied
    keys(data, {"action","case_id","event_id","proposal_id"},"confirm_intent")
    event = workflow.canonical_id(data["event_id"])
    case_id = workflow.canonical_id(data["case_id"])
    token = workflow.canonical_id(data["proposal_id"])
    signature = digest(["confirm_intent",data])
    prior = receipts(chat).filter(event_key=f"{chat.pk}/{event}").first()
    if prior:
        if prior.topic != aftercare.TOPIC or prior.payload.get("digest") != signature:
            raise Conflict("event_collision")
        case = Case.objects.get(tenant=chat.tenant, conversation=chat, pk=case_id)
        return dict(duplicate=True, aftercare=aftercare_state.snapshot(aftercare_state.last(case)),
                    applied_revision=prior.payload["revision"], replacement_case_id=prior.payload["replacement"])
    row = readings(chat).first()
    if not row or not current(chat,row,timezone.now()) or not enabled(chat):
        raise Conflict("stale_proposal")
    suggestion = (outcome(chat,row) or {}).get("proposal")
    if not suggestion or suggestion["case_id"] != case_id or suggestion["id"] != token:
        raise Conflict("stale_proposal")
    cmd = {k:suggestion[k] for k in ("action","case_id","offer_id","expected_revision")}
    cmd["event_id"] = event
    if suggestion["action"] == "request_change":
        cmd["fields"] = suggestion["fields"]
    return aftercare.command(LockedCase(chat.tenant,case_id), cmd, confirmation_signature=signature)
