"""Internal review notifications. The original text stays in the restricted inbox."""
from ..models import ChannelInput, Outbox

TOPIC = "channel.review_needed"


def _signal(item, latest=None):
    chat = item.thread.conversation
    event = latest or item.pk
    Outbox.objects.get_or_create(
        tenant_id=item.tenant_id, event_key=f"review/{item.pk}/{event}",
        defaults={"conversation": chat, "epoch": chat.epoch, "topic": TOPIC,
                  "payload": {"input": str(item.pk), "channel": str(item.channel_id),
                              "thread": str(item.thread_id), "latest": str(event),
                              "reason": "continuation" if latest else "unassigned"}})


def clear(item):
    Outbox.objects.filter(tenant_id=item.tenant_id, conversation_id=item.thread.conversation_id,
                          topic=TOPIC, state="queued", payload__input=str(item.pk)).update(state="cancelled")


def parked(item):
    """Also cover a backlog already present when the worker first detects ambiguity."""
    from .review import pending_rows
    rows = pending_rows(item)
    last = rows.values_list("pk", flat=True).last()
    if last:
        rows.filter(review_followup=False).update(review_followup=True)
    _signal(item, last)


def continuations(channel, incoming):
    """One signal per blocked peer in a signed envelope, even before the next worker tick."""
    if not incoming:
        return
    peers = {row.sender: row.pk for row in incoming}
    held = ChannelInput.objects.filter(tenant_id=channel.tenant_id, channel=channel, public=False,
        state="review", sender__in=peers).select_related("thread__conversation")
    blocked = {row.sender: row for row in held}
    if not blocked:
        return
    ChannelInput.objects.filter(tenant_id=channel.tenant_id, channel=channel, state="queued",
        pk__in=[row.pk for row in incoming if row.sender in blocked]).update(review_followup=True)
    for sender, item in blocked.items():
        _signal(item, peers[sender])
