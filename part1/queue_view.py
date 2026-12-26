"""Work queue with keyset pagination, labels from each conversation's version and a next step.

Uses the same access rules as axon.views.cases (accessible with queue=True), plus AXON 0.77's sales queue
(accessible with queue="sales": submitted requests without an owner that an employee may take), and the same
deal stage annotation; the difference is a cursor on (updated_at, id) instead of an offset,
so cases created on top during a traversal do not shift the pages.
"""
from datetime import datetime
from uuid import UUID

from django.db.models import Count, OuterRef, Q, Subquery

from architecture.profiles.validator import ID, require, string


def encode_cursor(when, key):
    return when.isoformat() + "|" + str(key)


def decode_cursor(text):
    stamp, sep, key = str(text).partition("|")
    if not sep:
        raise ValueError("cursor")
    when = datetime.fromisoformat(stamp)
    if when.tzinfo is None:
        raise ValueError("cursor")
    return when, UUID(key)


# AXON 0.77 aftercare_state.disposition: what happened to a submitted request after the guest asked to change it.
LIFECYCLE = {"cancelled": "Отмена одобрена: переведите сделку в «Отказ»", "replaced": "Заменена новой заявкой",
             "replacement_pending": "Изменённая заявка ждёт решения администратора", "rejected": "Изменение отклонено",
             "withdrawn": "Гость отозвал изменение", "reconciling": "Сверить незавершённую операцию"}


def next_step(*, mode, assignee, me, role, closed, review, kind, sale=False, lifecycle="current"):
    """One action or one concrete reason to wait, as the queue's «Дальше» column."""
    if closed:
        return "Закрыто"
    if review:
        return "Пересмотреть: гость подал заявку после отказа"
    if kind == "completed":
        return "Завершена"
    if kind == "lost":
        return "Отказ"
    if lifecycle in ("cancel_pending", "change_pending"):
        if role != "admin":
            return "Ждёт решения администратора по запросу гостя"
        return "Решить запрос гостя: " + ("отмена" if lifecycle == "cancel_pending" else "изменение")
    if mode == "waiting" and assignee is None:
        return "Взять диалог" if role == "employee" else "Ждёт сотрудника"
    if lifecycle in LIFECYCLE:
        return LIFECYCLE[lifecycle]
    if sale and assignee is None:
        return "Взять заявку" if role == "employee" else "Заявка ждёт сотрудника"
    if mode == "auto":
        return "Ассистент ведёт диалог"
    if assignee == me:
        return "Ответить гостю и перевести этап"
    return "У другого сотрудника"


FILTERS = ("profile", "version", "closed", "mode", "deal_stage", "overdue", "q", "cursor", "limit", "case", "attention")
ATTENTION = ("takeover", "sales", "review")


def attention_q(kind, tenant, actor):
    """Exact candidate filters shared by the work queue and its Summary drilldowns.

    A filtered row is a routing hint, not permission to mutate it: the actual
    take/sale/deal commands still lock and verify the current state.
    """
    from axon import views
    require(kind in ATTENTION, "attention")
    if kind == "takeover":
        return Q(assignee__isnull=True, conversation__owner__isnull=True,
                 conversation__mode="waiting", conversation__channel_thread__closed_at__isnull=True)
    if kind == "sales":
        return Q(pk__in=views.open_sales(tenant).values("pk"))
    # A new submission after refusal may need review even if the thread is
    # closed. Only a staff member who may see the case's deal state gets this.
    return Q(deal_review=True) & (Q() if actor.role == "admin" else Q(assignee=actor))



def booking_blocked(latest_change, previous_change) -> bool:
    """aftercare_state.restrictions on the queue's annotations: an open request or a retired one takes no booking."""
    return latest_change in ("draft", "pending", "approved") or previous_change in ("draft", "pending", "rejected", "withdrawn")


def filtered(query, tenant, actor):
    """The queue's rows for these filters and this actor. Summary and CSV export count the same rows."""
    from django.utils import timezone
    from axon import views
    from axon.deals import with_deal_stage
    from service import due_map, overdue_q, with_service
    for name in FILTERS:
        require(len(query.getlist(name)) <= 1, name)
    visible = views.accessible(tenant, actor, queue=True) | views.accessible(tenant, actor, queue="sales")
    rows = with_service(with_deal_stage(visible)).select_related(
        "conversation__customer", "conversation__channel_thread", "conversation__version__profile"
    ).defer("conversation__version__config", "conversation__version__profile__draft")
    code = query.get("profile")
    if code:
        string(code, ID, "profile")
        rows = rows.filter(conversation__version__profile__code=code)
    if "version" in query:
        number = int(query["version"])
        require(code and 0 < number < 2**31, "version")
        rows = rows.filter(conversation__version__number=number)
    closed = query.get("closed", "0")
    require(closed in ("0", "1", "all"), "closed")
    if closed != "all":
        rows = rows.filter(conversation__channel_thread__closed_at__isnull=closed == "0")
    if case := query.get("case"):
        # One row again (the card after a decision); the same access rules as the whole queue.
        try:
            rows = rows.filter(pk=UUID(case))
        except ValueError:
            raise ValueError("case") from None
    if mode := query.get("mode"):
        require(mode in ("auto", "waiting", "human"), "mode")
        rows = rows.filter(conversation__mode=mode)
    # The deal stage, the due date and the contact belong to the case: an employee filters only own cases.
    if stage := query.get("deal_stage"):
        string(stage, ID, "deal_stage")
        rows = own(rows, actor).filter(deal_stage=stage)
    if overdue := query.get("overdue"):
        require(overdue == "1", "overdue")
        rows = own(rows, actor).filter(overdue_q(due_map(tenant), timezone.now()))
    if "attention" in query:
        rows = rows.filter(attention_q(query["attention"], tenant, actor))
    if search := query.get("q"):
        # The same contact policy as axon.views.cases: a shared contact only through visible customers.
        from axon.customers import search_cases
        require(len(search) <= 100 and "\x00" not in search, "q")
        rows = search_cases(tenant, actor, own(rows, actor), search)
    return rows


def own(rows, actor):
    return rows if actor.role == "admin" else rows.filter(assignee=actor)


def slice_page(rows, query, largest):
    """Keyset page on (updated_at, id): rows created during a traversal do not shift it."""
    limit = int(query.get("limit", 50))
    require(1 <= limit <= largest, "limit")
    if "cursor" in query:
        when, key = decode_cursor(query["cursor"])
        rows = rows.filter(Q(updated_at__lt=when) | Q(updated_at=when, id__gt=key))
    found = list(rows.order_by("-updated_at", "id")[:limit + 1])
    more, found = len(found) > limit, found[:limit]
    return found, encode_cursor(found[-1].updated_at, found[-1].id) if more else None


def lifecycle_of(row) -> str:
    """The core's disposition when the page annotated it (page), «current» for other callers (CSV export)."""
    from axon.aftercare_state import disposition
    return disposition(row) if hasattr(row, "latest_change") else "current"


def with_links(rows):
    """aftercare_state.with_lifecycle plus the numbers of the original and the replacement case."""
    from axon.aftercare_state import with_lifecycle
    from axon.models import Aftercare
    incoming = Aftercare.objects.filter(tenant_id=OuterRef("tenant_id"), replacement_id=OuterRef("pk")).order_by("-revision")
    outgoing = Aftercare.objects.filter(tenant_id=OuterRef("tenant_id"), case_id=OuterRef("pk")).order_by("-revision")
    return with_lifecycle(rows).annotate(origin_number=Subquery(incoming.filter(case__conversation_id=OuterRef("conversation_id")).values("case__number")[:1]),
                                         origin_case=Subquery(incoming.filter(case__conversation_id=OuterRef("conversation_id")).values("case_id")[:1]),
                                         successor_number=Subquery(outgoing.filter(replacement__conversation_id=OuterRef("conversation_id")).values("replacement__number")[:1]),
                                         successor_case=Subquery(outgoing.filter(replacement__conversation_id=OuterRef("conversation_id")).values("replacement_id")[:1]))


def present(found, tenant, actor):
    """Queue rows: labels from each conversation's version; case content only for own cases."""
    from django.utils import timezone
    from axon import workflow
    from axon.models import Membership, ProfileVersion
    from service import due_map, is_overdue
    from workbench import operation_routes, routing
    graphs = {v["id"]: (v["config"].get("pipeline") or {}) for v in ProfileVersion.objects.filter(
        tenant=tenant, id__in={r.conversation.version_id for r in found}).values("id", "config")}
    now, dues = timezone.now(), due_map(tenant) if found else {}
    # One query per page: which rows are submitted requests waiting for a salesperson (AXON 0.77 open_sales).
    from axon import views
    sales = set(views.open_sales(tenant).filter(pk__in=[r.id for r in found]).values_list("pk", flat=True)) if found else set()

    readable = [r for r in found if actor.role == "admin" or r.assignee_id == actor.pk]
    active_owners = set(Membership.objects.filter(tenant=tenant, enabled=True, user__is_active=True,
                        pk__in={r.assignee_id for r in readable if r.assignee_id}).values_list("pk", flat=True))
    ops = operation_routes(tenant, [r.id for r in readable], now)
    link_ids = {getattr(r, key, None) for r in readable for key in ("origin_case", "successor_case")} - {None}
    linked = set(views.accessible(tenant, actor).filter(pk__in=link_ids).values_list("pk", flat=True)) if link_ids else set()

    def row(r):
        graph = graphs.get(r.conversation.version_id, {})
        stages = {s["id"]: s for s in graph.get("stages", [])}
        mine = actor.role == "admin" or r.assignee_id == actor.pk
        stage = stages.get(r.deal_stage) if mine else None
        closed_at = workflow.closed_at(r.conversation)
        due = dues.get(str(r.id))
        life = lifecycle_of(r) if mine else "current"
        work = routing(visible=mine, mode=r.conversation.mode, owner=r.assignee_id, me=actor.pk, role=actor.role,
                       closed=closed_at is not None, sale=r.id in sales, kind=stage["kind"] if stage else "open",
                       review=bool(r.deal_review) and mine, lifecycle=life,
                       latest_change=getattr(r, "latest_change", None), previous_change=getattr(r, "previous_change", None),
                       owner_unavailable=mine and r.assignee_id not in active_owners and r.assignee_id is not None,
                       pending=r.conversation.pending_input is not None, submitted=r.stage in ("requested", "submitted"),
                       priced=r.conversation.version.profile.code in ("hotel", "sport"),
                       **ops.get(r.id, {}))
        return {
            "id": r.id, "case_number": r.number, "chat_id": r.conversation_id, "openable": mine,
            "work": work,
            "profile": r.conversation.version.profile.code, "version": r.conversation.version.number,
            "mode": r.conversation.mode, "assignee": r.assignee_id, "closed_at": closed_at,
            "customer": r.conversation.customer.name if mine else None,
            "deal_stage": r.deal_stage if mine else None, "deal_review": r.deal_review if mine else None,
            "stage_title": stage["title"] if stage else None, "updated_at": r.updated_at,
            "cases_in_chat": getattr(r, "cases_in_chat", None), "sale": r.id in sales,
            "lifecycle": life if mine else None,
            "replaces": getattr(r, "origin_number", None) if mine else None,
            "replaced_by": getattr(r, "successor_number", None) if mine else None,
            "origin_id": r.origin_case if mine and getattr(r,"origin_case",None) in linked else None,
            "replacement_id": r.successor_case if mine and getattr(r,"successor_case",None) in linked else None,
            "booking_blocked": booking_blocked(getattr(r, "latest_change", None), getattr(r, "previous_change", None)) if mine else None,
            "due_at": due if mine else None,
            "overdue": is_overdue(due, now, closed=closed_at is not None, kind=r.deal_kind) if mine else None,
            "next": next_step(mode=r.conversation.mode, assignee=r.assignee_id, me=actor.pk, role=actor.role,
                              closed=closed_at is not None, review=bool(r.deal_review) and mine,
                              kind=stage["kind"] if stage else "open", sale=r.id in sales, lifecycle=life),
        }
    return [row(r) for r in found]


def page(request, tenant):
    from axon import views
    from axon.models import Case, ProfileVersion
    from django.core.exceptions import PermissionDenied
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    query = request.GET
    # The number of cases in the conversation, never their content (spec C02).
    siblings = (Case.objects.filter(tenant_id=OuterRef("tenant_id"), conversation_id=OuterRef("conversation_id"))
                .values("conversation_id").annotate(n=Count("id")).values("n"))
    rows = with_links(filtered(query, tenant, actor)).annotate(cases_in_chat=Subquery(siblings))
    found, after = slice_page(rows, query, 100)
    result = {"cases": present(found, tenant, actor), "next": after}
    code = query.get("profile")
    if code and "version" in query:
        version = ProfileVersion.objects.filter(tenant=tenant, profile__code=code, number=int(query["version"])).values("config").first()
        result["stages"] = (version["config"].get("pipeline") or {}).get("stages", []) if version else []
    return result
