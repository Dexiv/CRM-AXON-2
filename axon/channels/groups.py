"""A bounded quiet period and one immutable interpretation per group of plain texts."""
from datetime import timedelta

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from ..models import ChannelInput, ChannelThread
from ..core.limits import MESSAGE_CHARS
from .context import refers_to_closed_thread

MAX_PARTS = 5
MAX_AGE = timedelta(seconds=12)
ORDER = ("created_at", "arrival", "pk")


def ready(candidates, channel, now):
    """Filter in SQL so a peer still typing never blocks another ready conversation."""
    if not channel.collect_seconds:
        return candidates
    recent = ChannelInput.objects.filter(
        tenant_id=channel.tenant_id, channel=channel, public=False, sender=OuterRef("sender"),
        state="queued", case__isnull=True, kind="message", refs=[], review_followup=False, plain_text=True,
        created_at__gt=now - timedelta(seconds=channel.collect_seconds))
    immediate = ChannelThread.objects.filter(
        tenant_id=channel.tenant_id, channel=channel, closed_at__isnull=True, sender=OuterRef("sender")
    ).filter(~Q(conversation__mode="auto") | Q(conversation__cases__number__gt=1))
    collecting = Q(state="queued", case__isnull=True, thread__isnull=True, arrival__gt=0, plain_text=True,
                   occurred_at__isnull=False, kind="message", refs=[], review_followup=False,
                   created_at__gt=now - MAX_AGE)
    return candidates.exclude(collecting & Exists(recent) & ~Exists(immediate))


def _plain(row):
    return (row.kind == "message" and row.plain_text and not row.refs and not row.review_followup and row.arrival
            and row.occurred_at and row.occurred_at <= row.created_at and row.body.strip()
            and len(row.body) <= 512)


def collect(item, chat, channel):
    """Called once after binding a fresh unassigned head, under channel and conversation locks."""
    if (not channel.collect_seconds or chat.mode != "auto" or not _plain(item)
            or item.case.number != 1 or chat.cases.filter(tenant_id=channel.tenant_id).exclude(pk=item.case_id).exists()
            or refers_to_closed_thread(item)):
        return
    rows = ChannelInput.objects.select_for_update().filter(
        tenant_id=channel.tenant_id, channel=channel, sender=item.sender, public=False,
        state="queued").order_by(*ORDER)[:MAX_PARTS - 1]
    gap = timedelta(seconds=channel.collect_seconds)
    previous = item
    length = len(item.body)
    ids = []
    for row in rows:
        length += 1 + len(row.body)
        if (not _plain(row) or row.thread_id or row.case_id or row.arrival <= previous.arrival
                or length > MESSAGE_CHARS
                or not timedelta(0) <= row.created_at - previous.created_at <= gap
                or not timedelta(0) <= row.occurred_at - previous.occurred_at <= gap + timedelta(seconds=1)
                or row.created_at - item.created_at > MAX_AGE or row.occurred_at - item.occurred_at > MAX_AGE):
            break
        ids.append(row.pk)
        previous = row
    if ids:
        ChannelInput.objects.filter(tenant_id=channel.tenant_id, pk__in=ids).update(
            thread=item.thread, case=item.case, group_head=item, state="processing", updated_at=item.updated_at)


def _followers(head):
    return ChannelInput.objects.filter(tenant_id=head.tenant_id, group_head=head, thread_id=head.thread_id,
                                       case_id=head.case_id).order_by(*ORDER)


def lock_followers(head, *, skip_locked):
    rows = _followers(head).filter(state="processing")
    expected = rows.count()
    locked = list(rows.select_for_update(skip_locked=skip_locked).values_list("pk", flat=True))
    return len(locked) == expected


def content(head):
    """Reconstruct from pinned inputs, including after a restart or settings change."""
    parts = [(head.pk, head.body), *_followers(head).values_list("pk", "body")]
    return "\n".join(body for _, body in parts), [str(pk) for pk, _ in parts]


def complete(head, state):
    head.state = state
    head.save(update_fields=["state", "updated_at"])
    _followers(head).filter(state="processing").update(state=state, updated_at=head.updated_at)
