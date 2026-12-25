"""Post-consent requests for web clients. CRM only, with no supplier authority."""
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef
from django.utils import timezone

from architecture.profiles.validator import keys, require
from . import case_scope
from .aftercare_state import ACTIVE, available, last, origin, snapshot
from .confirmations import LockedCase, reviewer
from .core.common import Conflict, digest
from .models import Aftercare, Audit, Case, Message, Outbox
from .registry import turn_class
from .views import endpoint
from .workflow import canonical_id, closed_at, guard_input_event

GUEST = ("request_cancel", "request_change", "withdraw_request")
TOPIC = "aftercare.changed"


def append(locked, event, state, previous, replacement_id, *, reason="", replacement_proof=None):
    evidence = dict(locked.proof)
    if replacement_proof:
        evidence["replacement"] = replacement_proof
    entry = Aftercare.objects.create(
        tenant=locked.tenant, case=locked.case, offer_id=locked.request.offer_id,
        revision=previous.revision + 1 if previous else 1, event_id=event, actor=locked.actor,
        state=state, replacement_id=replacement_id, evidence=evidence, reason=reason)
    locked.case.save(update_fields=["updated_at"])
    Audit.objects.create(tenant=locked.tenant, actor=locked.actor, topic=TOPIC, payload={
        "event": event, "case": str(locked.case.pk), "state": state,
        "revision": entry.revision, "record": str(entry.pk), "submission": evidence["record"]})
    return entry


def replacement(locked, data, offer):
    """Seed public facts first so a subsequent edit runs the normal dependency resets."""
    chat = locked.chat
    cases = Case.objects.filter(tenant=locked.tenant, conversation=chat)
    child = case_scope.new_empty(chat, cases)
    fields = data["fields"]
    turn = turn_class(chat.version.config)(chat, None, case=child)
    turn.state = turn.restore()
    turn.now = timezone.now()
    hidden = turn.hidden | turn.context()["private"]
    known = {k:v for k,v in locked.case.fields.items() if k not in hidden}
    require(type(fields) is dict and (fields or "rate_id" in data)
            and not hidden.intersection(fields), "change_fields")
    turn.event_id = str(uuid4())
    turn.event("fields", known)
    child.fields, child.revision = turn.facts(), turn.state.seq
    source = turn_class(chat.version.config)(chat, None, case=locked.case)
    selection = source.issued_selection(offer.pk)
    if selection:
        child.focus["pending_rate"] = selection
    child.save()
    quote = dict(action="quote", event_id=str(uuid4()), case_id=str(child.pk))
    if fields:
        quote["fields"] = fields
    if "rate_id" in data:
        quote["rate_id"] = data["rate_id"]
    draft_turn = turn_class(chat.version.config)(chat, None, quote, case=child)
    draft_turn.replacement_quote = True
    result = draft_turn.run()
    if child.fields == known and data.get("rate_id", offer.evidence["rate_id"]) == offer.evidence["rate_id"]:
        raise Conflict("unchanged_request")
    return child, result


def original_contact(child):
    """Opt-in only. A different case can have overwritten Customer.contacts."""
    link = origin(child)
    if not link or link.state != "draft":
        raise Conflict("active_replacement_required")
    parent = LockedCase(child.tenant, link.case_id)
    parent.accepted(str(link.offer_id))
    if (parent.chat.pk != child.conversation_id or last(parent.case).pk != link.pk
            or parent.proof != link.evidence or not parent.case.fields.get("contact")):
        raise Conflict("contact_unavailable")
    return parent.case.fields["contact"]


def submitted(chat, child, event):
    """Part of the same transaction as the replacement's normal consent and receipt."""
    link = origin(child)
    if not link:
        return
    parent = LockedCase(chat.tenant, link.case_id)
    newest = last(parent.case)
    if newest.pk != link.pk or link.state != "draft":
        raise Conflict("stale_replacement")
    old = parent.accepted(str(link.offer_id))
    updated = LockedCase(chat.tenant, child.pk)
    if not updated.request:
        raise Conflict("missing_replacement_consent")
    new = updated.request.offer
    if (old.evidence["calculation"] == new.evidence["calculation"]
            and old.evidence["rate_id"] == new.evidence["rate_id"]
            and old.evidence["item"] == new.evidence["item"] and old.currency == new.currency):
        raise Conflict("unchanged_request")
    append(parent, event, "pending", link, child.pk, replacement_proof=updated.proof)


def command(locked, data, *, confirmation_signature=None):
    action = data.get("action")
    actor, chat, case = locked.actor, locked.chat, locked.case
    base = {"event_id", "action", "offer_id", "expected_revision"}
    if actor:
        require(action in ("approve", "reject"), "decision")
        keys(data, base | {"reason"}, "review")
        reason = data["reason"]
        require(type(reason) is str and reason.strip() and len(reason) <= 500, "reason")
    else:
        require(action in GUEST, "action")
        extra = {"fields"} | ({"rate_id"} & data.keys()) if action == "request_change" else set()
        keys(data, base | {"case_id"} | extra, "aftercare")
        require(canonical_id(data["case_id"]) == str(case.pk), "case")
    event = canonical_id(data["event_id"])
    guard_input_event(chat, event)
    key = f"{chat.pk}/{event}"
    signature = confirmation_signature or digest([TOPIC, str(actor.pk) if actor else None, str(case.pk), data])
    prior = Outbox.objects.filter(tenant=locked.tenant, event_key=key).first()
    entry = last(case)
    if prior:
        if prior.topic != TOPIC or prior.payload.get("digest") != signature:
            raise Conflict("event_collision")
        return dict(duplicate=True, aftercare=snapshot(entry), applied_revision=prior.payload["revision"],
                    replacement_case_id=prior.payload["replacement"])
    if Message.objects.filter(tenant=locked.tenant, conversation=chat, event_id=event+"/client").exists():
        raise Conflict("event_collision")
    if closed_at(chat) or chat.pending_input:
        raise Conflict("thread_closed" if closed_at(chat) else "interpretation_pending")
    expected = data["expected_revision"]
    require(type(expected) is int and expected >= 0, "revision")
    if expected != (entry.revision if entry else 0):
        raise Conflict("stale_revision")
    offer = locked.accepted(canonical_id(data["offer_id"]))
    result = {}
    if action in ("request_change", "request_cancel"):
        available(case)
        if locked.deal and locked.deal.target_kind != "open":
            raise Conflict("case_closed")
        if action == "request_change":
            if any(o.state in ("pending", "unknown") for o in locked.ops):
                raise Conflict("operation_unresolved")
            if any(o.state == "succeeded" for o in locked.confirmations):
                raise Conflict("supplier_decision_required")
            if chat.mode != "auto":
                raise Conflict("automation_stopped")
            child, result["replacement"] = replacement(locked, data, offer)
            current = append(locked, event, "draft", entry, child.pk)
        else:
            current = append(locked, event, "pending", entry, None)
    else:
        if not entry or entry.state not in ACTIVE or entry.offer_id != offer.pk:
            raise Conflict("no_active_request")
        proof = entry.evidence.get("replacement")
        if action == "approve":
            if locked.deal and locked.deal.target_kind != "open":
                raise Conflict("case_closed")
            if entry.state != "pending":
                raise Conflict("replacement_consent_required")
            if any(o.state in ("pending", "unknown") for o in locked.ops):
                raise Conflict("operation_unresolved")
            if any(o.state == "succeeded" for o in locked.confirmations):
                raise Conflict("supplier_decision_required")
            if entry.replacement_id:
                child = LockedCase(locked.tenant, entry.replacement_id)
                if (not child.request or child.proof != proof or child.confirmations
                        or child.chat.pk != chat.pk):
                    raise Conflict("replacement_mismatch")
                from .extensions.sales_flow import check_current
                check_current(child, child.request.offer)
        decision = {"approve":"approved", "reject":"rejected", "withdraw_request":"withdrawn"}[action]
        current = append(locked, event, decision, entry, entry.replacement_id,
                         reason=reason.strip() if actor else "", replacement_proof=proof)
    payload = dict(case=str(case.pk), event=event, action=action, digest=signature,
                   revision=current.revision, state=current.state,
                   replacement=str(current.replacement_id) if current.replacement_id else None)
    Outbox.objects.create(tenant=locked.tenant, conversation=chat, epoch=chat.epoch,
                          topic=TOPIC, event_key=key, payload=payload)
    return dict(result, aftercare=snapshot(current), duplicate=False, applied_revision=current.revision)


def guest(chat, case, actor, data, thread):
    if actor or thread or not turn_class(chat.version.config).priced:
        raise PermissionDenied
    return command(LockedCase(chat.tenant, case.pk), data)


@endpoint("GET", "POST")
def detail(request, data, tenant, case_id):
    actor = reviewer(request, tenant)
    locked = LockedCase(tenant, case_id, actor.pk)
    if locked.actor.user_id != request.user.pk:
        raise PermissionDenied
    if request.method == "POST":
        return command(locked, data)
    entries = Aftercare.objects.filter(tenant=tenant, case=locked.case).order_by("-revision")
    return dict(aftercare=snapshot(entries.first(), locked.request.offer_id if locked.request else None),
                history=list(entries.values("revision", "event_id", "actor_id", "offer_id", "replacement_id",
                                            "state", "reason", "evidence", "created_at")[:100]))


@endpoint("GET")
def queue(request, data, tenant):
    reviewer(request, tenant)
    require(set(request.GET) <= {"after"} and len(request.GET.getlist("after")) <= 1, "cursor")
    rows = Aftercare.objects.filter(tenant=tenant)
    later = rows.filter(case_id=OuterRef("case_id"), revision__gt=OuterRef("revision"))
    rows = rows.filter(state__in=ACTIVE).exclude(Exists(later))
    if "after" in request.GET:
        rows = rows.filter(pk__gt=canonical_id(request.GET["after"]))
    page = list(rows.order_by("pk")[:51])
    return dict(requests=[snapshot(e) for e in page[:50]], after=page[49].pk if len(page)>50 else None)
