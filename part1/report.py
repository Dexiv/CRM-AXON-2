"""E06: summary, workload, CSV export of the queue and JSON export of the audit journal.

Every number is computed on queue_view.filtered, the same rows and access rules as the queue
list, so a count equals the number of rows the list returns for the same filter. Offer totals
(the latest offer of each case) are kept apart from confirmed totals (cases whose submission
AXON verifies the same way as the deal card's `submission_verified`).
"""
import csv
import io
import re
from decimal import Decimal

HIDDEN = "[скрыто]"
# `token` as a whole word (verify_token, access_token), not the counters input_tokens/output_tokens of model usage.
SECRET = re.compile(r"secret|(?<![a-z])token(?![a-z])|password|passwd|credential|signature|digest|api_?key|"
                    r"authorization|cookie", re.IGNORECASE)
FORMULA = ("=", "+", "-", "@", "\t", "\r")
CSV_PAGE = 500
JOURNAL_PAGE = 200
CONFIRM_LIMIT = 1000
HEADER = ["Заявка", "Номер в разговоре", "Разговор", "Профиль", "Версия", "Режим", "Этап", "Клиент",
          "Срок", "Просрочена", "Дальше", "Закрыта", "Обновлена"]


def safe_cell(value) -> str:
    """A cell a spreadsheet will never run as a formula."""
    if value is None:
        return ""
    if type(value) is bool:
        return "да" if value else "нет"
    text = str(value)
    return "'" + text if text.startswith(FORMULA) else text


def csv_text(columns: list, rows: list, *, header: bool = True) -> str:
    """Semicolon-separated, as a spreadsheet with a Russian locale opens it."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    if header:
        writer.writerow(columns)
    writer.writerows([[safe_cell(v) for v in row] for row in rows])
    return out.getvalue()


def redact(value):
    """A copy without values under secret-looking keys, at any depth."""
    if isinstance(value, dict):
        return {k: HIDDEN if SECRET.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def add_total(totals: dict, currency: str, amount: Decimal) -> dict:
    return {**totals, currency: totals.get(currency, Decimal("0")) + amount}


def _actor(request, tenant, admin=False):
    from django.core.exceptions import PermissionDenied
    from axon import views
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    return views.member(request, tenant, admin=admin)


def _counts(rows, field):
    from django.db.models import Count
    return {key: n for key, n in rows.order_by().values_list(field).annotate(n=Count("id")).values_list(field, "n")}


def _verified(case, ops):
    """The deal card's rule: the submission record must be bound to its original guest action."""
    from axon.deals import submission_evidence
    from axon.registry import turn_class
    chat = case.conversation
    turn = turn_class(chat.version.config)(chat, None, case=case)
    turn.state = turn.restore()
    witness = turn.submission_record(ops)
    return witness if submission_evidence(chat, case, witness) else None


def money(rows, tenant):
    """Latest offer of every case apart from the cases whose submission is verified."""
    from axon.core.common import Conflict
    from axon.models import Case, Offer, Operation, Submission
    ids = rows.order_by().values("pk")
    offered, count = {}, 0
    for offer in Offer.objects.filter(tenant=tenant, case__in=ids).order_by("case_id", "-created_at").distinct("case_id"):
        offered, count = add_total(offered, offer.currency, offer.total), count + 1
    candidates = (Case.objects.filter(tenant=tenant, pk__in=Operation.objects.filter(
        tenant=tenant, case__in=ids, kind="request", state="succeeded").values("case_id"))
        | Case.objects.filter(tenant=tenant, pk__in=Submission.objects.filter(tenant=tenant, case__in=ids).values("case_id")))
    candidates = list(candidates.select_related("conversation__version").order_by("pk")[:CONFIRM_LIMIT + 1])
    confirmed, confirmed_count, unverifiable = {}, 0, 0
    for case in candidates[:CONFIRM_LIMIT]:
        ops = list(Operation.objects.filter(tenant=tenant, case=case).select_related("offer").order_by("pk"))
        try:
            witness = _verified(case, ops)
        except Conflict:
            # A case whose journal and projection disagree must not hide the rest of the summary.
            unverifiable += 1
            continue
        if witness is None:
            continue
        confirmed_count += 1
        if isinstance(witness[0], Operation):
            confirmed = add_total(confirmed, witness[0].offer.currency, witness[0].offer.total)
    as_text = lambda totals: {k: str(v) for k, v in sorted(totals.items())}  # noqa: E731
    return {"offered": {"count": count, "totals": as_text(offered)},
            "confirmed": {"count": confirmed_count, "totals": as_text(confirmed), "unverifiable": unverifiable,
                          "truncated": len(candidates) > CONFIRM_LIMIT}}


def workload(rows, tenant):
    """Per enabled member of the organization: cases in the filter, open ones and overdue ones."""
    from django.db.models import Count, Q
    from django.utils import timezone
    from axon.models import Membership
    from service import due_map, open_q, overdue_q
    late = overdue_q(due_map(tenant), timezone.now())
    stats = {r["assignee"]: r for r in rows.order_by().values("assignee").annotate(
        cases=Count("id"), open=Count("id", filter=open_q()), overdue=Count("id", filter=late))}
    members = Membership.objects.filter(tenant=tenant, enabled=True, user__is_active=True).select_related("user")
    return [{"member": m.pk, "name": m.user.username, "role": m.role,
             **{k: stats.get(m.pk, {}).get(k, 0) for k in ("cases", "open", "overdue")}}
            for m in members.order_by("user__username")]


def stage_titles(tenant, code):
    from axon.models import Profile
    profile = Profile.objects.filter(tenant=tenant, code=code, active__isnull=False).select_related("active").first()
    graph = (profile.active.config.get("pipeline") or {}) if profile else {}
    return {s["id"]: s["title"] for s in graph.get("stages", [])}


def summary(request, tenant):
    from django.utils import timezone
    from queue_view import filtered, own
    from service import due_map, overdue_q
    actor = _actor(request, tenant)
    rows = filtered(request.GET, tenant, actor)
    mine = own(rows, actor)
    titles = stage_titles(tenant, request.GET.get("profile", ""))
    stages = _counts(mine, "deal_stage")
    return {"total": rows.count(), "role": actor.role,
            "by_stage": [{"stage": k, "title": titles.get(k, k) if k else "Без воронки", "count": n}
                         for k, n in sorted(stages.items(), key=lambda kv: (kv[0] is None, kv[0] or ""))],
            "by_mode": _counts(rows, "conversation__mode"),
            "overdue": mine.filter(overdue_q(due_map(tenant), timezone.now())).count(),
            "money": money(mine, tenant),
            "workload": workload(rows, tenant) if actor.role == "admin" else None}


def export_queue(request, tenant):
    """One CSV page of the queue (up to 500 rows); the client follows `next` until it is empty."""
    from queue_view import filtered, present, slice_page
    actor = _actor(request, tenant)
    found, after = slice_page(filtered(request.GET, tenant, actor), request.GET, CSV_PAGE)
    lines = [[r["id"], r["case_number"], r["chat_id"], r["profile"], r["version"], r["mode"],
              r["stage_title"] or r["deal_stage"], r["customer"], r["due_at"].isoformat() if r["due_at"] else None,
              r["overdue"], r["next"], r["closed_at"].isoformat() if r["closed_at"] else None, r["updated_at"].isoformat()]
             for r in present(found, tenant, actor)]
    return {"csv": csv_text(HEADER, lines, header="cursor" not in request.GET), "rows": len(lines), "next": after}


def journal(request, tenant):
    """The organization's audit journal, newest first, in keyset pages. Administrator only."""
    from django.db.models import Q
    from architecture.profiles.validator import require
    from axon.models import Audit
    from queue_view import decode_cursor, encode_cursor
    _actor(request, tenant, admin=True)
    for name in ("cursor", "limit"):
        require(len(request.GET.getlist(name)) <= 1, name)
    limit = int(request.GET.get("limit", JOURNAL_PAGE))
    require(1 <= limit <= JOURNAL_PAGE, "limit")
    rows = Audit.objects.filter(tenant=tenant).select_related("actor__user")
    if "cursor" in request.GET:
        when, key = decode_cursor(request.GET["cursor"])
        rows = rows.filter(Q(created_at__lt=when) | Q(created_at=when, id__gt=key))
    found = list(rows.order_by("-created_at", "id")[:limit + 1])
    more, found = len(found) > limit, found[:limit]
    return {"records": [{"id": a.pk, "created_at": a.created_at, "topic": a.topic,
                         "actor": a.actor.user.username if a.actor_id else None, "payload": redact(a.payload)}
                        for a in found],
            "next": encode_cursor(found[-1].created_at, found[-1].id) if more else None}
