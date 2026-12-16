"""Correlate provider replies and approved publications without trusting quoted text."""
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.utils import timezone

from ..core.common import digest
from ..models import Audit, ChannelDelivery, ChannelInput, ChannelSource, ChannelThread, Message
from .http import external_key

PUBLICATIONS = ("story", "post", "reel", "ad", "share")


def _prior(item, *, scoped=True):
    rows = ChannelInput.objects.filter(tenant_id=item.tenant_id, channel_id=item.channel_id,
                                       sender=item.sender, public=False, state="done").exclude(pk=item.pk)
    if scoped and item.case_id:
        rows = rows.filter(case_id=item.case_id)
    if item.thread_id:
        return rows.filter(thread_id=item.thread_id)
    return rows.filter(thread__isnull=False, thread__closed_at__isnull=True)


def refers_to_closed_thread(item):
    """Never import text or facts from an earlier session with the same peer."""
    history = ChannelThread.objects.filter(tenant_id=item.tenant_id, channel_id=item.channel_id,
                                           sender=item.sender, closed_at__isnull=False)
    if item.occurred_at and history.filter(closed_at__gt=item.occurred_at).exists():
        return True
    keys = [ref["key"] for ref in item.refs if ref["kind"] == "message" and ref["key"]]
    if not keys:
        return False
    external = [external_key(item.channel, item.sender, key) for key in keys]
    return (ChannelInput.objects.filter(tenant_id=item.tenant_id, thread__in=history,
                                        external_id__in=external).exists()
            or ChannelDelivery.objects.filter(tenant_id=item.tenant_id, thread__in=history,
                                               state="sent", external_id__in=keys).exists())


@dataclass(frozen=True)
class Reply:
    parent: ChannelInput | None
    message: Message


def reply(item):
    """Only one exact reference to a message within this peer's open thread."""
    if len(item.refs) != 1 or item.refs[0]["kind"] != "message":
        return None
    key = item.refs[0]["key"]
    if not key or not item.occurred_at or item.occurred_at > item.created_at or refers_to_closed_thread(item):
        return None
    prior = _prior(item, scoped=False)
    own = prior.filter(external_id=external_key(item.channel, item.sender, key)).first()
    receipts = ChannelDelivery.objects.filter(tenant_id=item.tenant_id, thread__channel_id=item.channel_id,
        thread__sender=item.sender, thread__closed_at__isnull=True, state="sent", external_id=key)
    if item.thread_id:
        receipts = receipts.filter(thread_id=item.thread_id)
    sent = receipts.select_related("message").first()
    if own and not sent:
        parent = prior.filter(pk=own.group_head_id).first() if own.group_head_id else own
        if not parent or not own.occurred_at or own.occurred_at > item.occurred_at:
            return None
        msg = Message.objects.filter(tenant_id=item.tenant_id, conversation_id=parent.thread.conversation_id,
                                     event_id=f"{parent.pk}/client", author="client").first()
    elif sent and sent.message_id and not own and sent.updated_at <= item.occurred_at:
        msg = sent.message
        if msg.author == "employee" and sent.conversation.mode == "human":
            return Reply(None, msg)
        if msg.author != "assistant" or not msg.event_id.endswith("/assistant"):
            return None
        try:
            parent_id = UUID(msg.event_id.removesuffix("/assistant"))
        except ValueError:
            return None
        parent = prior.filter(pk=parent_id).first()
    else:
        return None
    if (not parent or not msg or not parent.case_id or msg.case_number != parent.case.number
            or (item.case_id and parent.case_id != item.case_id)
            or not parent.occurred_at or parent.occurred_at > item.occurred_at):
        return None
    return Reply(parent, msg)


def source_digest(source):
    return digest([str(source.pk), source.updated_at.isoformat(), source.summary,
                   source.expires_at.isoformat() if source.expires_at else None])


def publication(item, kind, key, *, expected=None):
    ref = {"kind": kind, "key": key, "status": "unknown"}
    if not key:
        return ref
    source = ChannelSource.objects.filter(tenant_id=item.tenant_id, channel_id=item.channel_id,
                                          kind=kind, key=key).first()
    if not source:
        if expected:
            return {**ref, "status": "changed"}
        return ref
    checksum = source_digest(source)
    if (expected is not None and expected != checksum) or source.updated_at > item.created_at:
        return {**ref, "status": "changed", "digest": checksum, "updated": source.updated_at.isoformat()}
    if source.expires_at and source.expires_at <= timezone.now():
        return {**ref, "status": "expired"}
    return {**ref, "summary": source.summary, "status": "approved",
            "updated": source.updated_at.isoformat(), "digest": checksum}


def fingerprint(origin):
    return tuple(origin.get(k) for k in ("kind", "key", "status", "updated", "digest"))


def recorded(item):
    trace = Audit.objects.filter(tenant_id=item.tenant_id, topic="case.command",
                                 payload__channel_input=str(item.pk), payload__case=str(item.case_id)).first()
    return trace.payload.get("origin", {}) if trace else {"status": "unknown"}


def _reuse(parent):
    old = recorded(parent)
    if old.get("status") != "approved":
        return old
    current = publication(parent, old["kind"], old["key"])
    if fingerprint(current) != fingerprint(old):
        return {**{k: v for k, v in current.items() if k != "summary"}, "status": "changed"}
    return current


def resolve(item):
    """An explicit bad reference never falls back to another publication."""
    if len(item.refs) > 1:
        return {"status": "ambiguous"}
    if item.refs:
        ref = item.refs[0]
        kind, key = ref["kind"], ref["key"]
        if kind in PUBLICATIONS:
            return publication(item, "post" if kind == "share" else kind, key, expected=ref.get("version"))
        if kind == "message":
            link = reply(item)
            if link and link.parent:
                return _reuse(link.parent)
        return {"status": "unknown"}
    if not item.case_id and _prior(item).values("case_id").distinct().count() > 1:
        return {}
    previous = _prior(item).exclude(refs=[]).filter(
        created_at__gte=timezone.now()-timedelta(hours=1)).order_by("-created_at", "-arrival", "-id").first()
    if previous:
        origin = _reuse(previous)
        if origin.get("status") == "approved":
            return {**origin, "inherited": True}
        if origin.get("status") == "changed":
            return origin
    return {}


def changed_topic(item, origin):
    if not item.refs or origin.get("status") != "approved":
        return False
    previous = _prior(item).exclude(refs=[]).order_by("-created_at", "-arrival", "-id").first()
    if not previous:
        return _prior(item).exists()
    return fingerprint(recorded(previous)) != fingerprint(origin)

