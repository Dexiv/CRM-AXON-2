"""Recover committed turn reservations without running a model or sending a message."""
import re
from datetime import timedelta
from uuid import UUID, uuid4

from django.db import transaction
from django.db.models import CharField, Exists, OuterRef, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from .channels.http import scope
from .channels.groups import complete, lock_followers
from .models import ChannelInput, Conversation, Message
from .registry import turn_class


def _abort(tenant, chat_id, pending_id, reason, *, cutoff=None):
    # Same order as a channel worker: inbox, conversation, customer (inside Turn).
    # A web client can choose any event UUID. Match the thread as well as the ID.
    rows = ChannelInput.objects.filter(tenant=tenant, pk=pending_id, state="processing",
                                       thread__conversation_id=chat_id)
    sweep = cutoff is not None
    item = rows.select_for_update(of=("self",), skip_locked=sweep).first()
    if sweep and item is None and rows.exists():
        return None  # Busy inbox. Never finalize just one side of this reservation.
    if item and not lock_followers(item, skip_locked=sweep):
        return None

    chats = Conversation.objects.filter(tenant=tenant, pk=chat_id, mode="auto", pending_input=pending_id)
    if sweep:
        chats = chats.filter(pending_since__lte=cutoff)
    chat = chats.select_for_update(skip_locked=sweep).first()
    if chat is None:
        return None

    # The inbound UUID already identifies a client message. A distinct command
    # preserves its meaning. The locked reservation is consumed exactly once.
    event_id = str(uuid4())
    source = Message.objects.filter(tenant=tenant, conversation=chat, author="client",
                                    event_id=f"{pending_id}/client").first()
    if source is None:
        return None  # Never guess a case for a reservation with missing history.
    case = chat.cases.get(tenant=tenant, number=source.case_number)
    turn = turn_class(chat.version.config)(chat, None, {"action": "handoff", "event_id": event_id}, case=case)
    turn.manual_reason = reason
    turn.trace["recovery"] = {"pending_id": str(pending_id), "reason": reason,
                              "started_at": chat.pending_since.isoformat()}
    if item:
        turn.trace["channel_input"] = str(item.pk)
    result = turn.run()
    if item:
        complete(item, "failed")
    notice = Message.objects.get(tenant=tenant, conversation=chat, author="system",
                                 event_id=f"{event_id}/system")
    return {**result, "reason": reason, "notification": notice.body}


@transaction.atomic
def abort_turn(tenant, chat_id, pending_id, reason):
    """Fail the specified reservation after a rolled-back interpretation attempt."""
    if pending_id is None or scope(tenant.slug).pk != tenant.pk:
        return None
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", reason):
        raise ValueError("invalid_reason_code")
    return _abort(tenant, chat_id, UUID(str(pending_id)), reason)


@transaction.atomic
def expire_one(slug):
    """Recover at most one overdue turn. Call periodically even when channels are idle."""
    tenant = scope(slug)
    cutoff = timezone.now() - timedelta(seconds=60)
    # Pick candidates without locking conversations ahead of inbox rows. Recheck
    # the token and deadline while taking the lock, skipping busy rows this pass.
    source = Message.objects.filter(tenant=tenant, conversation_id=OuterRef("pk"), author="client",
        event_id=Concat(Cast(OuterRef("pending_input"), CharField()), Value("/client")))
    candidates = Conversation.objects.filter(Exists(source),
        tenant=tenant, mode="auto", pending_input__isnull=False, pending_since__lte=cutoff,
    ).order_by("pending_since", "pk").values_list("pk", "pending_input")[:32]
    for chat_id, pending_id in candidates:
        if _abort(tenant, chat_id, pending_id, "interpretation_timeout", cutoff=cutoff) is not None:
            return True
    return False
