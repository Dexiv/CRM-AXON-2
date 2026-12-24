"""Work queue with keyset pagination, labels from each conversation's version and a next step.

Uses the same access rules as axon.views.cases (accessible with queue=True) and the same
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


def next_step(*, mode, assignee, me, role, closed, review, kind):
    """One action or one concrete reason to wait, as the queue's «Дальше» column."""
    if closed:
        return "Закрыто"
    if review:
        return "Пересмотреть: гость подал заявку после отказа"
    if kind == "completed":
        return "Завершена"
    if kind == "lost":
        return "Отказ"
    if mode == "waiting" and assignee is None:
        return "Взять диалог" if role == "employee" else "Ждёт сотрудника"
    if mode == "auto":
        return "Ассистент ведёт диалог"
    if assignee == me:
        return "Ответить гостю и перевести этап"
    return "У другого сотрудника"


def page(request, tenant):
    from axon import views, workflow
    from axon.deals import with_deal_stage
    from axon.models import ProfileVersion
    actor = views.member(request, tenant)
    query = request.GET
    for name in ("profile", "version", "closed", "mode", "deal_stage", "q", "cursor", "limit"):
        require(len(query.getlist(name)) <= 1, name)
    from axon.models import Case
    # The number of cases in the conversation, never their content (spec C02).
    siblings = (Case.objects.filter(tenant_id=OuterRef("tenant_id"), conversation_id=OuterRef("conversation_id"))
                .values("conversation_id").annotate(n=Count("id")).values("n"))
    rows = with_deal_stage(views.accessible(tenant, actor, queue=True)).annotate(cases_in_chat=Subquery(siblings)).select_related(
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
    if mode := query.get("mode"):
        require(mode in ("auto", "waiting", "human"), "mode")
        rows = rows.filter(conversation__mode=mode)
    if stage := query.get("deal_stage"):
        string(stage, ID, "deal_stage")
        if actor.role != "admin":
            rows = rows.filter(assignee=actor)
        rows = rows.filter(deal_stage=stage)
    if search := query.get("q"):
        # The same contact policy as axon.views.cases: a shared contact only through visible customers.
        from axon.customers import search_cases
        require(len(search) <= 100 and "\x00" not in search, "q")
        if actor.role != "admin":
            rows = rows.filter(assignee=actor)
        rows = search_cases(tenant, actor, rows, search)
    limit = int(query.get("limit", 50))
    require(1 <= limit <= 100, "limit")
    if "cursor" in query:
        when, key = decode_cursor(query["cursor"])
        rows = rows.filter(Q(updated_at__lt=when) | Q(updated_at=when, id__gt=key))
    found = list(rows.order_by("-updated_at", "id")[:limit + 1])
    more, found = len(found) > limit, found[:limit]
    graphs = {v["id"]: (v["config"].get("pipeline") or {}) for v in ProfileVersion.objects.filter(
        tenant=tenant, id__in={r.conversation.version_id for r in found}).values("id", "config")}

    def row(r):
        graph = graphs.get(r.conversation.version_id, {})
        stages = {s["id"]: s for s in graph.get("stages", [])}
        own = actor.role == "admin" or r.assignee_id == actor.pk
        stage = stages.get(r.deal_stage) if own else None
        closed_at = workflow.closed_at(r.conversation)
        return {
            "id": r.id, "case_number": r.number, "chat_id": r.conversation_id,
            "profile": r.conversation.version.profile.code, "version": r.conversation.version.number,
            "mode": r.conversation.mode, "assignee": r.assignee_id, "closed_at": closed_at,
            "customer": r.conversation.customer.name if own else None,
            "deal_stage": r.deal_stage if own else None, "deal_review": r.deal_review if own else None,
            "stage_title": stage["title"] if stage else None, "updated_at": r.updated_at, "cases_in_chat": r.cases_in_chat,
            "next": next_step(mode=r.conversation.mode, assignee=r.assignee_id, me=actor.pk, role=actor.role,
                              closed=closed_at is not None, review=bool(r.deal_review) and own,
                              kind=stage["kind"] if stage else "open"),
        }

    result = {"cases": [row(r) for r in found],
              "next": encode_cursor(found[-1].updated_at, found[-1].id) if more else None}
    if code and "version" in query:
        version = ProfileVersion.objects.filter(tenant=tenant, profile__code=code, number=int(query["version"])).values("config").first()
        result["stages"] = (version["config"].get("pipeline") or {}).get("stages", []) if version else []
    return result
