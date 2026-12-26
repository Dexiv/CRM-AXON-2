"""«Диалоги»: conversations (not cases) of every channel and the whole history of one of them.

Access follows the core:
- the list shows the conversations of the cases an actor may see in the work queue (axon.views.accessible
  with queue=True plus the sales queue, as queue_view does): the administrator sees all of them, including
  assistant-led ones; an employee sees own conversations, those waiting for a person and submitted requests
  of the sales queue. Content (last message, the guest's digits, the customer's name) is shown only for a
  conversation with a case the actor may open (accessible() without a queue: administrator or assignee),
  as the queue hides the content of rows that are not one's own;
- the history needs at least one case the actor may open and contains only messages of such cases, so no
  sibling case is leaked.

Polling, no push: the list is keyset-paged on (last activity, id); the history is read forward with
`after=<seq>` (oldest first within the page) or backwards with `before=<seq>`; without a cursor it is the
newest page, oldest first.
"""
import re
from uuid import UUID

from architecture.profiles.validator import require

PAGE = 50
HISTORY = 100
PREVIEW = 120
FILTERS = ("all", "assistant", "waiting", "mine")
TITLES = {"telegram": "Telegram", "whatsapp": "WhatsApp", "instagram": "Instagram"}
TELEGRAM_LIMIT = 4096


def channel_kind(provider: str | None, *, staff: bool) -> str:
    if provider:
        return provider
    return "staff" if staff else "web"


def display_name(kind: str, sender: str | None, *, visible: bool, customer: str | None = None) -> str:
    """No names from the messenger (the core keeps only the numeric id): the last four digits at most."""
    if kind in TITLES:
        name = f"Гость {TITLES[kind]}"
        return f"{name} …{sender[-4:]}" if visible and sender else name
    if kind == "staff":
        return customer if visible and customer else "Клиент"
    return "Веб-гость"


def preview(body: str | None) -> str | None:
    if body is None:
        return None
    text = re.sub(r"\s+", " ", body).strip()
    return text if len(text) <= PREVIEW else text[:PREVIEW - 1] + "…"


def _single(query, name: str):
    values = query.getlist(name)
    require(len(values) <= 1, name)
    return values[0] if values else None


def _number(value, name: str, low: int, high: int) -> int:
    require(type(value) is str and value.isdigit() and low <= int(value) <= high, name)
    return int(value)


def parse_list_query(query) -> dict:
    from queue_view import decode_cursor
    require(set(query.keys()) <= {"filter", "limit", "cursor", "chat"}, "query")
    name = _single(query, "filter") or "all"
    require(name in FILTERS, "filter")
    limit = _single(query, "limit")
    cursor = _single(query, "cursor")
    spec = {"filter": name, "limit": _number(limit, "limit", 1, PAGE) if limit is not None else PAGE,
            "cursor": decode_cursor(cursor) if cursor is not None else None}
    if chat := _single(query, "chat"):
        require(name == "all" and limit is None and cursor is None, "chat")
        try:
            spec["chat"] = UUID(chat)
        except ValueError:
            raise ValueError("chat") from None
    elif "chat" in query:
        raise ValueError("chat")
    return spec


def parse_messages_query(query) -> dict:
    require(set(query.keys()) <= {"after", "before", "limit"}, "query")
    after, before, limit = (_single(query, k) for k in ("after", "before", "limit"))
    require(after is None or before is None, "cursor")
    return {"after": _number(after, "after", 0, 2**63 - 1) if after is not None else None,
            "before": _number(before, "before", 1, 2**63 - 1) if before is not None else None,
            "limit": _number(limit, "limit", 1, HISTORY) if limit is not None else HISTORY}


def actions(*, mode: str, owner, me, role: str, closed: bool) -> dict:
    """What the UI offers: takeover (administrator, assistant-led), take (waiting), reply (own), request."""
    open_ = not closed
    return {"can_takeover": open_ and mode == "auto" and role == "admin",
            "can_take": open_ and mode == "waiting",
            "can_reply": open_ and mode == "human" and owner == me,
            "can_request": open_ and mode != "auto"}


# Server side.

def _listed_cases(tenant, actor):
    from axon import views
    from axon.models import Case
    if actor.role == "admin":
        return Case.objects.filter(tenant=tenant)
    return views.accessible(tenant, actor, queue=True) | views.accessible(tenant, actor, queue="sales")


def _rows(tenant, actor, spec):
    from django.db.models import F, OuterRef, Q, Subquery
    from django.db.models.functions import Coalesce
    from axon.models import Conversation, Message
    rows = Conversation.objects.filter(tenant=tenant)
    if actor.role != "admin":
        rows = rows.filter(pk__in=_listed_cases(tenant, actor).values("conversation_id"))
    rows = {"all": rows, "assistant": rows.filter(mode="auto"), "waiting": rows.filter(mode="waiting"),
            "mine": rows.filter(owner=actor)}[spec["filter"]]
    last = Message.objects.filter(tenant_id=OuterRef("tenant_id"), conversation_id=OuterRef("pk")).order_by("-seq")
    rows = rows.annotate(activity=Coalesce(Subquery(last.values("created_at")[:1]), F("created_at")))
    if "chat" in spec:
        rows = rows.filter(pk=spec["chat"])
    if spec["cursor"]:
        when, key = spec["cursor"]
        rows = rows.filter(Q(activity__lt=when) | Q(activity=when, id__gt=key))
    return rows.select_related("customer", "channel_thread", "version__profile").defer(
        "version__config", "version__profile__draft").order_by("-activity", "id")


def _openable(tenant, actor, chat_ids) -> dict:
    """Case numbers per conversation that the actor may open (administrator: all)."""
    from axon import views
    found = {}
    for chat, number in views.accessible(tenant, actor).filter(conversation_id__in=chat_ids).values_list(
            "conversation_id", "number"):
        found.setdefault(chat, set()).add(number)
    return found


def _last_messages(tenant, openable) -> dict:
    from django.db.models import Q
    from axon.models import Message
    if not openable:
        return {}
    allowed = Q()
    for chat, numbers in openable.items():
        allowed |= Q(conversation_id=chat, case_number__in=numbers)
    rows = (Message.objects.filter(tenant=tenant).filter(allowed).order_by("conversation_id", "-seq")
            .distinct("conversation_id").values("conversation_id", "body", "author", "created_at"))
    return {r["conversation_id"]: r for r in rows}


def _context(tenant, chats) -> dict:
    """Threads, staff-made conversations, cases with a staff request, queued channel input and owner names."""
    from axon.models import Audit, ChannelInput, ChannelThread, Membership
    from axon import views
    from staff_intake import TOPIC
    ids = [c.pk for c in chats]
    threads = {t.conversation_id: t for t in ChannelThread.objects.filter(tenant=tenant, conversation_id__in=ids)
               .select_related("channel")}
    records = Audit.objects.filter(tenant=tenant, topic=TOPIC, payload__kind="created",
                                   payload__chat__in=[str(i) for i in ids]).values_list("payload__chat", "payload__case", "payload__origin")
    staff, requests = {UUID(chat) for chat, _, origin in records if origin not in ("dialogue","web_dialogue")}, {UUID(case) for _, case, _ in records}
    waiting = set()
    if threads:
        pairs = {(t.channel_id, t.sender) for t in threads.values()}
        waiting = set(ChannelInput.objects.filter(
            tenant=tenant, public=False, state__in=("queued", "processing"),
            channel_id__in={p[0] for p in pairs}, sender__in={p[1] for p in pairs}).values_list("channel_id", "sender").distinct())
    owners = dict(Membership.objects.filter(tenant=tenant, pk__in={c.owner_id for c in chats if c.owner_id})
                  .values_list("pk", "user__username"))
    active = set(Membership.objects.filter(tenant=tenant, pk__in=owners, enabled=True, user__is_active=True)
                 .values_list("pk", flat=True))
    sales = set(views.open_sales(tenant).filter(conversation_id__in=ids).values_list("pk", flat=True))
    return {"threads": threads, "staff": staff, "requests": requests, "waiting": waiting, "owners": owners,
            "active": active, "sales": sales}


def _header(chat, ctx, *, visible: bool) -> dict:
    from axon.workflow import closed_at
    thread = ctx["threads"].get(chat.pk)
    kind = channel_kind(thread.channel.provider if thread else None, staff=chat.pk in ctx["staff"])
    closed = closed_at(chat)
    queued = bool(thread) and closed is None and (thread.channel_id, thread.sender) in ctx["waiting"]
    return {"chat_id": chat.pk, "profile": chat.version.profile.code, "channel": kind,
            "display_name": display_name(kind, thread.sender if thread else None, visible=visible,
                                         customer=chat.customer.name),
            "mode": chat.mode, "interpreting": chat.mode == "auto" and (chat.pending_input is not None or queued),
            "owner": chat.owner_id, "owner_name": ctx["owners"].get(chat.owner_id), "epoch": chat.epoch,
            "owner_unavailable": chat.mode == "human" and chat.owner_id not in ctx["active"],
            "closed_at": closed, "created_at": chat.created_at}


def _cases(rows, ctx, readable=None) -> list:
    return [{"id": r["id"], "case_number": r["number"],
             "stage": r["stage"] if readable is None or r["number"] in readable else None,
             "request": r["id"] in ctx["requests"] if readable is None or r["number"] in readable else None,
             "sale": r["id"] in ctx["sales"]} for r in sorted(rows, key=lambda r: r["number"])]


def listing(request, tenant) -> dict:
    """GET inbox?filter=all|assistant|waiting|mine&cursor=&limit=: one page of conversations."""
    from django.core.exceptions import PermissionDenied
    from axon import views
    from queue_view import encode_cursor
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    spec = parse_list_query(request.GET)
    found = list(_rows(tenant, actor, spec)[:spec["limit"] + 1])
    more, found = len(found) > spec["limit"], found[:spec["limit"]]
    ids = [c.pk for c in found]
    openable, ctx = _openable(tenant, actor, ids), _context(tenant, found)
    last = _last_messages(tenant, openable)
    cases = {}
    for row in _listed_cases(tenant, actor).filter(conversation_id__in=ids).values("id", "number", "stage", "conversation_id"):
        cases.setdefault(row["conversation_id"], []).append(row)

    def item(chat):
        message = last.get(chat.pk)
        return {**_header(chat, ctx, visible=chat.pk in openable), "openable": chat.pk in openable,
                "preview": preview(message["body"]) if message else None,
                "last_author": message["author"] if message else None, "last_at": chat.activity,
                "cases": _cases(cases.get(chat.pk, []), ctx, openable.get(chat.pk, set()))}
    return {"conversations": [item(c) for c in found],
            "next": encode_cursor(found[-1].activity, found[-1].pk) if more else None}


def _page(rows, spec):
    if spec["after"] is not None:
        return list(rows.filter(seq__gt=spec["after"]).order_by("seq")[:spec["limit"]]), None
    if spec["before"] is not None:
        rows = rows.filter(seq__lt=spec["before"])
    newest = list(rows.order_by("-seq")[:spec["limit"] + 1])
    return list(reversed(newest[:spec["limit"]])), len(newest) > spec["limit"]


def messages(request, tenant, chat_id) -> dict:
    """GET inbox/<chat>?after=|before=&limit=: the conversation's messages of the cases the actor may open."""
    from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
    from axon import views
    from axon.core.limits import MESSAGE_CHARS
    from axon.models import Audit, ChannelDelivery, Conversation, Message
    from channel_greeting import SENT_TOPIC
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    spec = parse_messages_query(request.GET)
    numbers = _openable(tenant, actor, [chat_id]).get(chat_id)
    if not numbers:
        raise ObjectDoesNotExist
    chat = Conversation.objects.select_related("customer", "version__profile").defer(
        "version__config", "version__profile__draft").get(tenant=tenant, pk=chat_id)
    ctx = _context(tenant, [chat])
    rows = Message.objects.filter(tenant=tenant, conversation=chat, case_number__in=numbers)
    page, more_before = _page(rows.select_related("employee__user"), spec)
    states = dict(ChannelDelivery.objects.filter(tenant=tenant, message_id__in=[m.pk for m in page])
                  .values_list("message_id", "state"))
    greetings = set(Audit.objects.filter(tenant=tenant, topic=SENT_TOPIC, payload__chat=str(chat.pk))
                    .values_list("payload__seq", flat=True))
    header = _header(chat, ctx, visible=True)
    visible_cases = chat.cases.filter(tenant=tenant, number__in=numbers).values("id", "number", "stage")
    return {**header, "cases": _cases(list(visible_cases), ctx),
            **actions(mode=chat.mode, owner=chat.owner_id, me=actor.pk, role=actor.role,
                      closed=header["closed_at"] is not None),
            "reply_limit": TELEGRAM_LIMIT if header["channel"] in TITLES else MESSAGE_CHARS,
            "last_seq": rows.order_by("-seq").values_list("seq", flat=True).first() or 0,
            "more_before": more_before,
            "messages": [{"seq": m.seq, "author": m.author, "body": m.body, "created_at": m.created_at,
                          "case_number": m.case_number,
                          "author_name": m.employee.user.username if m.employee_id else None,
                          "greeting": m.author == "assistant" and m.seq in greetings,
                          "delivery": states.get(m.pk)} for m in page]}
