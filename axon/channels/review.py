"""Admin review of a blocked peer. Ownership and assigning an input are separate decisions."""
import hashlib
import re
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone

from architecture.profiles.validator import keys, require
from ..core.common import Conflict
from ..models import Audit, Channel, ChannelDelivery, ChannelInput, Membership, Message, Outbox
from ..registry import turn_class
from ..views import endpoint, member
from ..workflow import canonical_id, status
from .choices import annotate_review
from .http import annotate_refs

ORDER = ("created_at", "arrival", "pk")
PAGE = 20
EVENT_FIELDS = ("id", "body", "kind", "refs", "created_at", "occurred_at", "state")


def _pending(tenant_id, channel_id, peers, threads):
    # Webhooks normally have no thread until the worker reaches them.
    return ChannelInput.objects.filter(
        Q(thread__isnull=True) | Q(thread_id__in=threads),
        tenant_id=tenant_id, channel_id=channel_id, sender__in=peers, public=False,
        state="queued", case__isnull=True).order_by(*ORDER)


def pending_rows(item):
    return _pending(item.tenant_id, item.channel_id, [item.sender], [item.thread_id])


def queue_digest(item):
    """Bind the decision to the held input and every ordered, immutable input ID."""
    snapshot = hashlib.sha256(item.pk.bytes)
    for pk in pending_rows(item).values_list("pk", flat=True).iterator():
        snapshot.update(pk.bytes)
    return snapshot.hexdigest()


def _page(channel, items, start):
    # Read the IDs once for the page, independently of the visible tail limit.
    # A concurrent change after this snapshot invalidates the next write.
    peers = {item.sender: item for item in items}
    tails = _pending(channel.tenant_id, channel.pk, peers, [i.thread_id for i in items])
    snapshots = {peer: hashlib.sha256(item.pk.bytes) for peer, item in peers.items()}
    counts = dict.fromkeys(peers, 0)
    visible = {peer: [] for peer in peers}
    for peer, pk in tails.values_list("sender", "pk").iterator():
        snapshots[peer].update(pk.bytes)
        if start <= counts[peer] < start + PAGE:
            visible[peer].append(pk)
        counts[peer] += 1
    ids = [pk for page in visible.values() for pk in page]
    events = {row["id"]: row for row in tails.filter(pk__in=ids).values(*EVENT_FIELDS)}
    held = [{key: getattr(item, key) for key in EVENT_FIELDS} for item in items]
    annotate_refs(channel, [*held, *events.values()])
    annotate_review(channel, held)
    groups = []
    for item, event in zip(items, held):
        chat = item.thread.conversation
        peer = item.sender
        groups.append({
            "input": event, "thread_id": item.thread_id, "chat_id": chat.pk,
            "mode": chat.mode, "owner": chat.owner_id, "owner_epoch": chat.epoch,
            "owner_unavailable": chat.mode == "human" and not item.owner_active,
            "expected_seq": item.last_seq or 0, "expected_queue": snapshots[peer].hexdigest(),
            "pending_count": counts[peer], "pending": [events[pk] for pk in visible[peer] if pk in events],
            "next_pending_offset": start + PAGE if counts[peer] > start + PAGE else None,
        })
    return groups


@endpoint("GET")
def queue(request, data, tenant, channel_id):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    member(request, tenant, admin=True)
    channel = Channel.objects.get(tenant=tenant, pk=channel_id)
    for name in ("input_id", "offset", "pending_offset"):
        require(len(request.GET.getlist(name)) <= 1, name)
    offset = int(request.GET.get("offset", 0))
    start = int(request.GET.get("pending_offset", 0))
    require(0 <= offset <= 10**7 and 0 <= start <= 10**7, "offset")
    require(not start or "input_id" in request.GET, "input_id")
    rows = ChannelInput.objects.filter(tenant=tenant, channel=channel, state="review", public=False,
                                       case__isnull=True, thread__closed_at__isnull=True)
    if "input_id" in request.GET:
        rows = rows.filter(pk=canonical_id(request.GET["input_id"]))
    latest = Message.objects.filter(tenant=tenant, conversation_id=OuterRef("thread__conversation_id"))
    active = Membership.objects.filter(tenant=tenant, pk=OuterRef("thread__conversation__owner_id"),
                                       enabled=True, user__is_active=True)
    rows = rows.select_related("thread__conversation").annotate(
        last_seq=Subquery(latest.order_by("-seq").values("seq")[:1]), owner_active=Exists(active))
    items = list(rows.order_by(*ORDER)[offset:offset + PAGE + 1])
    return {"groups": _page(channel, items[:PAGE], start) if items else [],
            "next_offset": offset + PAGE if len(items) > PAGE else None}


@endpoint("POST")
def handoff(request, data, tenant, channel_id, input_id):
    from .routing import _channel, _check

    channel = _channel(request, tenant, channel_id)
    keys(data, {"event_id", "expected_seq", "expected_queue", "reason", "case_id"}, "review_handoff")
    require(type(data["expected_queue"]) is str and re.fullmatch("[0-9a-f]{64}", data["expected_queue"]),
            "expected_queue")
    item = ChannelInput.objects.select_for_update().get(
        tenant=tenant, channel=channel, pk=input_id, public=False, thread__isnull=False, group_head__isnull=True)
    chat, actor, key, signature, previous = _check(
        request, data, tenant, channel, item.thread, "review_handoff", item)
    case = chat.cases.get(tenant=tenant, pk=canonical_id(data["case_id"]))
    if previous:
        return {**status(chat, case), "duplicate": True}
    if item.state != "review" or item.case_id:
        raise Conflict("input_not_awaiting_review")
    if queue_digest(item) != data["expected_queue"]:
        raise Conflict("queue_changed")
    if chat.mode != "auto":
        raise Conflict("already_transferred")

    # The case anchors only the system notice. Neither the held input nor its
    # follow-ups are spent as commands, assigned to the case or interpreted.
    command = {"action": "handoff", "event_id": str(uuid4())}
    turn = turn_class(chat.version.config)(chat, None, command, case=case)
    turn.manual_reason = "channel_review"
    turn.trace["review_event"] = data["event_id"]
    result = turn.run()
    cancelled = ChannelDelivery.objects.filter(
        tenant=tenant, selection_for=item, state="queued").update(state="cancelled", updated_at=timezone.now())
    details = {"event": data["event_id"], "action": "review_handoff", "input": str(item.pk),
               "case": str(case.pk), "case_number": case.number, "handoff_event": command["event_id"],
               "cancelled": cancelled, "digest": signature, "queue_digest": data["expected_queue"]}
    Audit.objects.create(tenant=tenant, actor=actor, topic="channel.review_handoff",
                         payload={**details, "reason": data["reason"].strip()})
    Outbox.objects.create(tenant=tenant, conversation=chat, epoch=chat.epoch,
                          event_key=key, topic="channel.review_handoff", payload=details)
    return result
