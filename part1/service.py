"""E03: due dates, team notes and in-app notifications as service records of a case.

The records live in the tenant's append-only, RLS-scoped audit log (no new tables in the
core). A note or a due date never touches the case, its events, deal journal or submission,
so `submission_verified` and the deal revision cannot change because of them. Writers of
one case are serialized by a lock on the case row; the newest due record is the current one.
"""
from datetime import datetime, timezone

from architecture.profiles.validator import keys, require

NOTE = "part1.case_note"
DUE = "part1.case_due"
NOTE_LIMIT = 1000
DONE_KINDS = ("completed", "lost")
SHOWN_NOTES = 100
FIRST_YEAR, LAST_YEAR = 2000, 2100
# The log is append-only, so a loop of writes would grow it for good: bounds per case.
DUE_CHANGES = 200
NOTES_PER_CASE = 500


def clean_note(text: object) -> str:
    require(type(text) is str, "text")
    text = text.strip()
    require(0 < len(text) <= NOTE_LIMIT and "\x00" not in text, "text")
    return text


def clean_due(value: object) -> str | None:
    """None clears the due date; otherwise an ISO moment with a zone, stored in UTC."""
    if value is None:
        return None
    require(type(value) is str and len(value) <= 40, "due")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("due") from None
    require(moment.tzinfo is not None and FIRST_YEAR <= moment.year < LAST_YEAR, "due")
    return moment.astimezone(timezone.utc).isoformat()


def due_change(current: str | None, due: str | None, count: int) -> None:
    """A new due record must change the due date, and a case keeps at most DUE_CHANGES of them."""
    from axon.core.common import Conflict
    if due == current:
        raise Conflict("due_unchanged")
    if count >= DUE_CHANGES:
        raise Conflict("due_limit")


def note_allowed(count: int) -> None:
    from axon.core.common import Conflict
    if count >= NOTES_PER_CASE:
        raise Conflict("note_limit")


def is_overdue(due: datetime | None, now: datetime, *, closed: bool, kind: str) -> bool:
    """A closed conversation or a completed or lost deal is never overdue."""
    return due is not None and due < now and not closed and kind not in DONE_KINDS


def with_service(rows):
    """Annotate cases with the kind of the current deal stage (the deal journal is indexed by case)."""
    from django.db.models import OuterRef, Subquery, TextField, Value
    from django.db.models.functions import Coalesce
    from axon.models import DealTransition
    kind = DealTransition.objects.filter(tenant_id=OuterRef("tenant_id"), case_id=OuterRef("pk")).order_by("-revision")
    return rows.annotate(deal_kind=Coalesce(Subquery(kind.values("target_kind")[:1]), Value("open"), output_field=TextField()))


def due_map(tenant) -> dict:
    """The current due date of every case that has one: a single pass over the due records of the tenant.

    The audit log has no index on the payload, so a per-case lookup would scan it once per case.
    """
    from django.db.models.fields.json import KeyTextTransform
    from axon.models import Audit
    rows = (Audit.objects.filter(tenant=tenant, topic=DUE).annotate(case_key=KeyTextTransform("case", "payload"))
            .order_by("case_key", "-created_at", "-id").distinct("case_key").values_list("case_key", "payload"))
    return {key: datetime.fromisoformat(payload["due"]) if payload.get("due") else None for key, payload in rows}


def overdue_q(dues: dict, now: datetime):
    """The SQL form of is_overdue for cases annotated by with_service."""
    from django.db.models import Q
    late = [key for key, due in dues.items() if due is not None and due < now]
    return Q(pk__in=late) & open_q()


def open_q():
    from django.db.models import Q
    return Q(conversation__channel_thread__closed_at__isnull=True) & ~Q(deal_kind__in=DONE_KINDS)


def _case(tenant, actor, case_id, *, lock=False):
    """Only someone who can open the case card (admin or assignee) sees its service records."""
    from axon import views
    from axon.models import Membership
    rows = views.accessible(tenant, actor)
    case = rows.select_for_update().get(pk=case_id) if lock else rows.get(pk=case_id)
    if lock and not Membership.objects.filter(tenant=tenant, pk=actor.pk, enabled=True, role=actor.role,
                                              user__is_active=True).exists():
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    return case


def _due_records(tenant, case):
    from axon.models import Audit
    return Audit.objects.filter(tenant=tenant, topic=DUE, payload__case=str(case.pk))


def describe(tenant, case):
    from django.utils import timezone as tz
    from axon.models import Audit
    from axon.workflow import closed_at
    annotated = with_service(type(case).objects.filter(tenant=tenant, pk=case.pk)).select_related(
        "conversation__channel_thread").get()
    last = _due_records(tenant, case).select_related("actor__user").order_by("-created_at", "-id").first()
    due = datetime.fromisoformat(last.payload["due"]) if last and last.payload.get("due") else None
    notes = (Audit.objects.filter(tenant=tenant, topic=NOTE, payload__case=str(case.pk))
             .select_related("actor__user").order_by("-created_at", "-id")[:SHOWN_NOTES])
    return {"case_id": case.pk, "due": due, "due_version": _due_records(tenant, case).count(),
            "due_by": last.actor.user.username if due and last.actor_id else None,
            "overdue": is_overdue(due, tz.now(), closed=closed_at(annotated.conversation) is not None,
                                  kind=annotated.deal_kind),
            "notes": [{"id": n.pk, "author": n.actor.user.username if n.actor_id else None,
                       "created_at": n.created_at, "text": n.payload["text"]} for n in notes]}


def add_note(tenant, actor, case, data):
    from axon.models import Audit
    from axon.workflow import canonical_id
    keys(data, {"action", "text", "event_id"}, "note")
    text, event = clean_note(data["text"]), canonical_id(data["event_id"])
    previous = Audit.objects.filter(tenant=tenant, topic=NOTE, payload__case=str(case.pk), payload__event=event).first()
    if previous:
        if previous.actor_id != actor.pk or previous.payload["text"] != text:
            from axon.core.common import Conflict
            raise Conflict("event_collision")
        return
    note_allowed(Audit.objects.filter(tenant=tenant, topic=NOTE, payload__case=str(case.pk)).count())
    Audit.objects.create(tenant=tenant, actor=actor, topic=NOTE,
                         payload={"case": str(case.pk), "event": event, "text": text})


def set_due(tenant, actor, case, data):
    from axon.core.common import Conflict
    from axon.models import Audit
    keys(data, {"action", "due", "expected"}, "due")
    due = clean_due(data["due"])
    require(type(data["expected"]) is int and data["expected"] >= 0, "expected")
    records = _due_records(tenant, case)
    count = records.count()
    if data["expected"] != count:
        raise Conflict("stale_due")
    last = records.order_by("-created_at", "-id").first()
    due_change(last.payload.get("due") if last else None, due, count)
    Audit.objects.create(tenant=tenant, actor=actor, topic=DUE, payload={"case": str(case.pk), "due": due})


def case_service(request, data, tenant, case_id):
    """GET: due date and notes; POST action=note or action=due. Notes are never sent to the guest."""
    from django.core.exceptions import PermissionDenied
    from axon import views
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    if request.method == "GET":
        return describe(tenant, _case(tenant, actor, case_id))
    require(data.get("action") in ("note", "due"), "action")
    case = _case(tenant, actor, case_id, lock=True)
    (add_note if data["action"] == "note" else set_due)(tenant, actor, case, data)
    return describe(tenant, case)


def notifications(request, tenant):
    """Counters for the queue screen and the latest conversations handed to me."""
    from django.core.exceptions import PermissionDenied
    from django.utils import timezone as tz
    from axon import views
    from axon.models import Audit
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    mine = with_service(views.accessible(tenant, actor).filter(assignee=actor)).filter(open_q())
    handed = (Audit.objects.filter(tenant=tenant, topic="case.command", payload__action="transfer",
                                   payload__owner=str(actor.pk))
              .select_related("actor__user").order_by("-created_at", "-id")[:10])
    return {"assigned": mine.count(), "overdue": mine.filter(overdue_q(due_map(tenant), tz.now())).count(),
            "handed": [{"chat_id": a.payload["chat"], "cases": 1 + len(a.payload.get("related_cases", [])),
                        "by": a.actor.user.username if a.actor_id else None, "created_at": a.created_at}
                       for a in handed]}
