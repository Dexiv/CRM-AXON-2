"""E01: a conversation created by an employee on behalf of a new or existing customer.

AXON has no staff intake command (its POST /chats is the web guest's entry, case_scope.create is the guest's
own new case), so this module composes the core's commands instead of writing their records itself:
1. the customer is an existing one the actor may see (directory.visible_customers) or a new record;
2. the conversation and its first case are created as axon.views.chats does, on the active version;
3. the core moves it to a person with its own `handoff` (reason `staff_intake`, the hook recovery.py also
   uses) and the creator takes it with the staff command `take`, so mode, owner, epoch, events, audit and
   outbox are written by AXON's Turn.run and stay reproducible;
4. what the employee typed is NOT written into the case facts: those must be reproducible from the guest's
   events (deals.Deal compares them), and a guest submission is the evidence a completed deal needs. The
   staff snapshot is a separate, append-only service record (topic part1.staff_intake). Creating it is
   the first submission; a significant change (any profile field) makes a new revision that needs a new
   submission, the earlier submitted snapshot stays. Completion with guest evidence stays closed (AXON
   answers submission_required), as the specification requires for a manual request.
Duplicates: the event key is idempotent (same key and body give the same answer, another body is
refused), and an open case of the same customer and profile is reported before a second one is created.
"""
import re
from datetime import date, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from architecture.profiles.validator import ID, keys, require, string

SOURCES = {"phone": "Телефон", "visit": "Визит", "channel": "Канал"}
TOPIC = "part1.staff_intake"
COMMENT_LIMIT = 500
REASON_LIMIT = 500
TEXT_LIMIT = 500
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
# The journal is append-only and folded on every card open: corrections of one case are bounded.
REVISIONS = 200
BOUNDS = ("values", "min", "max", "max_length")


def _text(value: object, limit: int, path: str, *, empty=False) -> str:
    require(type(value) is str, path)
    text = value.strip()
    require((empty or text) and len(text) <= limit and all(ch.isprintable() or ch == "\n" for ch in text), path)
    return text


def _value(spec: dict, value: object):
    kind, path = spec.get("type"), "facts." + spec["id"]
    if kind == "number":
        require(type(value) is int and spec.get("min", -2**31) <= value <= spec.get("max", 2**31), path)
    elif kind == "boolean":
        require(type(value) is bool, path)
    elif kind == "choice":
        require(type(value) is str and value in spec.get("values", ()), path)
    elif kind == "date":
        require(type(value) is str and DAY.fullmatch(value) is not None, path)
        date.fromisoformat(value)
    elif kind == "datetime":
        require(type(value) is str and len(value) <= 40, path)
        moment = datetime.fromisoformat(value)
        require(moment.tzinfo is not None, path)
    else:
        return _text(value, spec.get("max_length", TEXT_LIMIT), path)
    return value


def clean_facts(fields: list, facts: object) -> dict:
    """Only fields of the profile, each by its own type and bounds. Absent fields stay absent."""
    require(type(facts) is dict, "facts")
    specs = {f["id"]: f for f in fields}
    require(facts.keys() <= specs.keys(), "facts")
    return {key: _value(specs[key], value) for key, value in facts.items()}


def _uuid(value: object, path: str) -> str:
    require(type(value) is str, path)
    try:
        require(str(UUID(value)) == value, path)
    except ValueError:
        raise ValueError(path) from None
    return value


def parse_customer(value: object) -> dict:
    require(type(value) is dict, "customer")
    if "id" in value:
        keys(value, {"id"}, "customer")
        return {"id": _uuid(value["id"], "customer.id")}
    keys(value, {"name"} | ({"contact"} & value.keys()), "customer")
    from directory import clean_contact, clean_name
    contact = clean_contact(value.get("contact"))
    return {"name": clean_name(value["name"]), **({"contact": contact} if contact else {})}


def parse_create(data: dict) -> dict:
    keys(data, {"profile", "customer", "source", "facts", "event_id"} | ({"comment", "allow_duplicate"} & data.keys()),
         "intake")
    string(data["profile"], ID, "profile")
    require(type(data["source"]) is str and data["source"] in SOURCES and type(data["facts"]) is dict, "intake")
    require(type(data.get("allow_duplicate", False)) is bool, "allow_duplicate")
    return {"profile": data["profile"], "customer": parse_customer(data["customer"]), "source": data["source"],
            "facts": data["facts"], "comment": _text(data.get("comment", ""), COMMENT_LIMIT, "comment", empty=True),
            "event": _uuid(data["event_id"], "event_id"), "allow_duplicate": data.get("allow_duplicate", False)}


def _expected(data: dict) -> int:
    require(type(data["expected"]) is int and 0 < data["expected"] < 2**31, "expected")
    return data["expected"]


def parse_amend(data: dict) -> dict:
    keys(data, {"action", "expected", "facts", "comment", "reason", "event_id"}, "amend")
    return {"expected": _expected(data), "facts": data["facts"],
            "comment": _text(data["comment"], COMMENT_LIMIT, "comment", empty=True),
            "reason": _text(data["reason"], REASON_LIMIT, "reason"), "event": _uuid(data["event_id"], "event_id")}


def parse_submit(data: dict) -> dict:
    keys(data, {"action", "expected", "event_id"}, "submit")
    return {"expected": _expected(data), "event": _uuid(data["event_id"], "event_id")}


def signature(actor_id, data: dict) -> str:
    from axon.core.common import digest
    return digest(["part1.staff_intake", str(actor_id), data])


def revision_allowed(revision: int) -> None:
    from axon.core.common import Conflict
    if revision >= REVISIONS:
        raise Conflict("intake_limit")


def fields_of(config: dict, *, private: set) -> list:
    """The fields a staff member may fill in one version, with their bounds; no other definition keys."""
    return [{"id": f["id"], "title": f.get("title", f["id"]), "type": f["type"], "private": f["id"] in private,
             **{k: f[k] for k in BOUNDS if k in f}} for f in config["profile"]["fields"]]


def changed_keys(before: dict, after: dict) -> list:
    return sorted(k for k in before.keys() | after.keys() if before.get(k, ...) != after.get(k, ...))


def fold(records: list) -> dict:
    """The current revision, the last submitted snapshot and the entries of the journal, oldest first."""
    require(records and records[0]["kind"] == "created" and records[0]["revision"] == 1, "journal")
    state = {"revision": 0, "facts": {}, "comment": "", "submitted_revision": 0, "submitted_facts": {}, "entries": []}
    for record in records:
        kind = record["kind"]
        if kind in ("created", "amended"):
            require((kind == "created") == (state["revision"] == 0) and record["revision"] == state["revision"] + 1,
                    "journal")
            state = {**state, "revision": record["revision"], "facts": record["facts"], "comment": record["comment"]}
            if kind == "created":
                state = {**state, "submitted_revision": 1, "submitted_facts": record["facts"]}
        else:
            require(kind == "submitted" and record["revision"] == state["revision"], "journal")
            state = {**state, "submitted_revision": record["revision"], "submitted_facts": state["facts"]}
        entry = {k: record[k] for k in ("kind", "revision", "reason", "changed") if k in record}
        state = {**state, "entries": [*state["entries"], entry]}
    return {**state, "needs_resubmission": bool(changed_keys(state["submitted_facts"], state["facts"]))}


# Server side: the records live in the tenant's append-only, RLS-scoped audit log.

def _records(tenant, case):
    from axon.models import Audit
    return list(Audit.objects.filter(tenant=tenant, topic=TOPIC, payload__case=str(case.pk))
                .select_related("actor__user").order_by("created_at", "id"))


def describe(tenant, case) -> dict:
    """The staff record of a case for those who may open its card. A guest-made case answers staff=false."""
    rows = _records(tenant, case)
    if not rows:
        return {"case_id": case.pk, "staff": False}
    from case_form import form_of
    state = fold([r.payload for r in rows])
    first = rows[0]
    config = case.conversation.version.config
    # The fields of the version this conversation is pinned to: a correction is validated against them (amend).
    fields = fields_of(config, private=set(form_of(config)["private"]))
    entries = [{**entry, "author": r.actor.user.username if r.actor_id else None, "created_at": r.created_at}
               for entry, r in zip(state["entries"], rows)]
    return {**state, "entries": entries, "fields": fields, "case_id": case.pk, "staff": True, "chat_id": first.payload["chat"],
            "source": first.payload["source"], "source_title": ("Веб-чат" if first.payload.get("origin")=="web_dialogue" else SOURCES[first.payload["source"]]),
            "author": first.actor.user.username if first.actor_id else None, "created_at": first.created_at,
            "customer_new": first.payload["customer_new"], "profile": first.payload["profile"]}


def _replay(tenant, actor, event, sign, kind):
    """The same key with the same body answers again; with another body it is refused."""
    from axon.core.common import Conflict
    from axon.models import Audit
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"{tenant.pk}/{TOPIC}/{event}"])
    prior = Audit.objects.filter(tenant=tenant, topic=TOPIC, payload__event=event).first()
    if prior and (prior.payload.get("digest") != sign or prior.payload["kind"] != kind or prior.actor_id != actor.pk):
        raise Conflict("event_collision")
    return prior


def _customer(tenant, actor, spec):
    from axon.models import Customer
    from directory import visible_customers
    if "id" in spec:
        return visible_customers(tenant, actor).select_for_update(of=("self",)).get(pk=spec["id"]), False
    contacts = {"contact": spec["contact"]} if "contact" in spec else {}
    return Customer.objects.create(tenant=tenant, name=spec["name"], contacts=contacts), True


def _open_duplicate(tenant, customer, profile) -> bool:
    from axon.models import Case
    from service import open_q, with_service
    rows = Case.objects.filter(tenant=tenant, conversation__customer=customer, conversation__version__profile=profile)
    return with_service(rows).filter(open_q()).exists()


def _start(tenant, customer, profile):
    """The core's own records: a conversation as POST /chats makes it, its handoff and the creator's take."""
    from axon.models import Case, Conversation
    from axon.registry import turn_class
    handler = turn_class(profile.active.config)
    chat = Conversation.objects.create(tenant=tenant, customer=customer, version=profile.active)
    case = Case.objects.create(tenant=tenant, conversation=chat, stage=handler.initial(profile.active.config))
    return chat, case, handler


def _hand_to(actor, chat, case, handler, event):
    handoff = handler(chat, None, {"action": "handoff", "event_id": str(uuid5(NAMESPACE_URL, f"{event}/handoff"))},
                      case=case)
    handoff.manual_reason = "staff_intake"
    handoff.run()
    handler(chat, actor, {"action": "take", "event_id": str(uuid5(NAMESPACE_URL, f"{event}/take")),
                          "case_id": str(case.pk)}, case=case).run()


def create(tenant, actor, data) -> dict:
    from axon import views
    from axon.core.common import Conflict
    from axon.models import Audit, Profile
    request = parse_create(data)
    sign = signature(actor.pk, data)
    prior = _replay(tenant, actor, request["event"], sign, "created")
    if prior:
        # A creator who has handed the conversation over learns nothing more from a replay.
        case = views.accessible(tenant, actor).filter(pk=prior.payload["case"]).first()
        if case is None:
            return {"case_id": prior.payload["case"], "staff": True, "duplicate": True}
        return {**describe(tenant, case), "case_number": case.number, "duplicate": True}
    profile = Profile.objects.select_related("active").get(tenant=tenant, code=request["profile"], active__isnull=False)
    facts = clean_facts(profile.active.config["profile"]["fields"], request["facts"])
    customer, new = _customer(tenant, actor, request["customer"])
    if not new and not request["allow_duplicate"] and _open_duplicate(tenant, customer, profile):
        raise Conflict("open_case_exists")
    chat, case, handler = _start(tenant, customer, profile)
    Audit.objects.create(tenant=tenant, actor=actor, topic="case.command", payload={
        "case": str(case.pk), "case_number": case.number, "event": request["event"], "action": "staff_intake",
        "from": case.stage, "to": case.stage, "mode": chat.mode, "source": request["source"], "chat": str(chat.pk)})
    _hand_to(actor, chat, case, handler, request["event"])
    Audit.objects.create(tenant=tenant, actor=actor, topic=TOPIC, payload={
        "kind": "created", "case": str(case.pk), "chat": str(chat.pk), "event": request["event"], "digest": sign,
        "revision": 1, "source": request["source"], "facts": facts, "comment": request["comment"],
        "customer_new": new, "profile": profile.code})
    return {**describe(tenant, case), "case_number": case.number, "customer": customer.pk}


def _history(tenant, actor, case, event, action, extra):
    from axon.models import Audit
    Audit.objects.create(tenant=tenant, actor=actor, topic="case.command", payload={
        "case": str(case.pk), "case_number": case.number, "event": event, "action": action,
        "mode": case.conversation.mode, **extra})


def amend(tenant, actor, case, data) -> dict:
    from axon.core.common import Conflict
    from axon.models import Audit
    request = parse_amend(data)
    sign = signature(actor.pk, {**data, "case": str(case.pk)})
    if _replay(tenant, actor, request["event"], sign, "amended"):
        return {**describe(tenant, case), "duplicate": True}
    state = describe(tenant, case)
    if not state["staff"]:
        raise Conflict("not_staff_intake")
    if request["expected"] != state["revision"]:
        raise Conflict("stale_intake")
    revision_allowed(state["revision"])
    facts = clean_facts(case.conversation.version.config["profile"]["fields"], request["facts"])
    changed = changed_keys(state["facts"], facts)
    if not changed and request["comment"] == state["comment"]:
        raise Conflict("intake_unchanged")
    Audit.objects.create(tenant=tenant, actor=actor, topic=TOPIC, payload={
        "kind": "amended", "case": str(case.pk), "event": request["event"], "digest": sign,
        "revision": state["revision"] + 1, "facts": facts, "comment": request["comment"],
        "reason": request["reason"], "changed": changed})
    _history(tenant, actor, case, request["event"], "staff_amend", {"changed": changed})
    return describe(tenant, case)


def resubmit(tenant, actor, case, data) -> dict:
    from axon.core.common import Conflict
    from axon.models import Audit
    request = parse_submit(data)
    sign = signature(actor.pk, {**data, "case": str(case.pk)})
    if _replay(tenant, actor, request["event"], sign, "submitted"):
        return {**describe(tenant, case), "duplicate": True}
    state = describe(tenant, case)
    if not state["staff"]:
        raise Conflict("not_staff_intake")
    if request["expected"] != state["revision"]:
        raise Conflict("stale_intake")
    if not state["needs_resubmission"]:
        raise Conflict("already_submitted")
    Audit.objects.create(tenant=tenant, actor=actor, topic=TOPIC, payload={
        "kind": "submitted", "case": str(case.pk), "event": request["event"], "digest": sign,
        "revision": state["revision"]})
    _history(tenant, actor, case, request["event"], "staff_submit", {})
    return describe(tenant, case)


def case_intake(request, data, tenant, case_id):
    """GET: the staff record of the case; POST action=amend|submit. Only who may open the card (admin, assignee)."""
    from django.core.exceptions import PermissionDenied
    from axon import views
    from service import _case
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    if request.method == "GET":
        return describe(tenant, _case(tenant, actor, case_id))
    require(data.get("action") in ("amend", "submit"), "action")
    case = _case(tenant, actor, case_id, lock=True)
    return (amend if data["action"] == "amend" else resubmit)(tenant, actor, case, data)


def form(tenant, code) -> dict:
    """The fields of the active version a staff member may fill, with their bounds, and the sources."""
    from axon.models import Profile
    from case_form import form_of
    string(code, ID, "profile")
    config = Profile.objects.select_related("active").get(tenant=tenant, code=code, active__isnull=False).active.config
    return {"profile": code, "fields": fields_of(config, private=set(form_of(config)["private"])), "sources": SOURCES}


def intake(request, data, tenant):
    """GET ?profile=: the form; POST: create. Any enabled member of the organization."""
    from django.core.exceptions import PermissionDenied
    from axon import views
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    if request.method == "GET":
        require(set(request.GET) == {"profile"}, "query")
        return form(tenant, request.GET["profile"])
    return create(tenant, actor, data)
