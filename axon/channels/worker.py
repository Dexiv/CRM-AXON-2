"""Short PostgreSQL claims, one peer at a time. Network calls always outside claims."""
from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from ..models import (Audit, Case, Channel, ChannelDelivery, ChannelInput, ChannelThread,
                      Conversation, Customer, Membership, Message)
from .. import diagnostics
from ..registry import turn_class
from ..workflow import Pending
from . import attention, choices, groups
from .context import changed_topic, fingerprint, refers_to_closed_thread, reply, resolve
from .http import scope, setting


def _thread(channel, item):
    tenant = channel.tenant
    if item.thread_id:
        return item.thread  # A claimed input can never migrate to a later session.
    history = ChannelThread.objects.filter(tenant=tenant, channel=channel, sender=item.sender)
    thread = history.filter(closed_at__isnull=True).first()
    if thread:
        return thread
    version = channel.profile.active
    if not version:
        raise ValueError("no_profile")
    customer_id = (history.filter(closed_at__isnull=False).order_by("-closed_at", "-id")
                   .values_list("conversation__customer_id", flat=True).first())
    if customer_id is None:
        customer_id = Customer.objects.create(tenant=tenant, name=f"Гость · {channel.provider}").pk
    chat = Conversation.objects.create(tenant=tenant, customer_id=customer_id, version=version)
    Case.objects.create(tenant=tenant, conversation=chat, stage=turn_class(version.config).initial(version.config))
    return ChannelThread.objects.create(tenant=tenant, conversation=chat, channel=channel, sender=item.sender)


def _next(channel):
    rows = ChannelInput.objects.filter(tenant_id=channel.tenant_id, channel=channel, public=False)
    # A later input for the same peer cannot jump past an earlier in-flight turn.
    earlier = rows.filter(sender=OuterRef("sender")).exclude(pk=OuterRef("pk")).filter(
        Q(state__in=("review", "processing")) | Q(state="queued", case__isnull=False) |
        (Q(state="queued", case__isnull=True) & (
            Q(created_at__lt=OuterRef("created_at")) |
            Q(created_at=OuterRef("created_at"), arrival__lt=OuterRef("arrival")) |
            Q(created_at=OuterRef("created_at"), arrival=OuterRef("arrival"), pk__lt=OuterRef("pk")))))
    now = timezone.now()
    stale = now - timedelta(seconds=90)
    candidates = (rows.select_for_update().filter(group_head__isnull=True)
                  .filter(Q(state="queued") | Q(state="processing", updated_at__lt=stale))
                  .filter(Q(case__isnull=False) | ~Exists(earlier)))
    return groups.ready(candidates, channel, now).order_by(*groups.ORDER).first()


def enqueue(thread, message):
    if thread.closed_at or message.author not in ("assistant", "employee"):
        return
    ChannelDelivery.objects.get_or_create(tenant_id=thread.tenant_id, message=message,
                                           thread=thread, conversation_id=thread.conversation_id)


def _bind(item, chat):
    """Called with channel, input and chat locked. An unresolved input owns no case."""
    if item.case_id:
        return True
    cases = chat.cases.filter(tenant_id=chat.tenant_id)
    candidates = list(cases.order_by("number")[:2])
    if len(candidates) == 1 and candidates[0].number == 1 and not item.review_followup:
        case = candidates[0]
        if (chat.mode == "auto" and item.channel.review_topics and item.refs
                and (case.fields or case.focus) and not refers_to_closed_thread(item)
                and changed_topic(item, resolve(item))):
            item.state = "review"
            item.save(update_fields=["thread", "state", "updated_at"])
            attention.parked(item)
            return False
        item.case = case
    elif link := reply(item):
        item.case = cases.get(number=link.message.case_number)
    else:
        item.state = "review"
        item.save(update_fields=["thread", "state", "updated_at"])
        attention.parked(item)
        choices.offer(item.channel, chat, item)
        return False
    return True


def _apply(item, chat, resolved=None, original=None):
    text, inputs = groups.content(item)
    data = {"action": "message", "event_id": str(item.pk),
            "text": text if text.strip() else "[Вложение без текста]"}
    turn = turn_class(chat.version.config)(chat, None, data, case=item.case)
    turn.external_channel = True
    turn.inbound_at = min(item.occurred_at, item.created_at) if item.occurred_at else None
    origin = resolve(item)
    turn.origin = origin
    turn.trace["channel_input"] = str(item.pk)
    if len(inputs) > 1:
        turn.trace["channel_inputs"] = inputs
    turn.trace["origin"] = {k: v for k, v in origin.items() if k != "summary"}
    if original is not None and original != origin:
        # No result from the model may survive replacement or expiry of the source.
        turn.manual_reason = "source_changed"
        turn.trace["original_origin"] = {k: v for k, v in original.items() if k != "summary"}
        turn.origin = original
    elif refers_to_closed_thread(item):
        turn.manual_reason = "previous_thread"
    elif not item.body.strip():
        turn.manual_reason = "attachment_review"
    elif origin.get("status") in ("ambiguous", "changed") or any(
            r["kind"] == "unknown" or not r["key"] for r in item.refs):
        turn.manual_reason = "source_changed" if origin.get("status") == "changed" else "ambiguous_reference"
    elif turn.case.fields and (changed_topic(item, origin) or origin.get("status") in ("unknown", "expired")):
        turn.manual_reason = "topic_changed"
    elif item.occurred_at and ChannelInput.objects.filter(
            tenant_id=item.tenant_id, thread=item.thread, case_id=item.case_id, state="done",
            occurred_at__gt=item.occurred_at).exists():
        turn.manual_reason = "out_of_order"
    if not turn.manual_reason and any(r["kind"] == "message" for r in item.refs):
        link = reply(item)
        if link:
            turn.trace["reply_to_seq"] = link.message.seq
        if not link or link.message.author != "assistant":
            turn.manual_reason = "unverified_reply"
        else:
            turn.reply_event = link.message.event_id
    result = turn.run(resolved)
    if isinstance(result, Pending):
        return result, origin
    msg = Message.objects.filter(tenant_id=item.tenant_id, conversation=chat,
                                 event_id=f"{item.pk}/assistant").first()
    if msg:
        enqueue(item.thread, msg)
    groups.complete(item, "done")
    return None, origin


def process_one(slug, channel_id):
    with transaction.atomic():
        tenant = scope(slug)
        channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id, enabled=True)
        item = _next(channel)
        if item is None:
            return False
        fresh = item.state == "queued" and not item.case_id and not item.thread_id
        item.thread = _thread(channel, item)
        if item.thread.closed_at:
            item.state = "failed"
            item.save(update_fields=["state", "updated_at"])
            return True
        chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=item.thread.conversation_id)
        if item.state == "processing" and chat.pending_input != item.pk:
            # Handoff happened after phase one. Its durable input stays in history.
            groups.complete(item, "done" if chat.mode != "auto" else "failed")
            return True
        if not _bind(item, chat):
            return True
        item.state = "processing"
        item.save(update_fields=["thread", "case", "state", "updated_at"])
        if fresh:
            groups.collect(item, chat, channel)
        pending, original = _apply(item, chat)
        claim_time = item.updated_at
    if pending is None:
        return True
    try:
        return _finish(slug, channel_id, item.pk, claim_time, diagnostics.resolve(pending, tenant), original)
    except (ValueError, RuntimeError, OverflowError):
        from ..recovery import abort_turn
        with transaction.atomic():
            tenant = scope(slug)
            current = ChannelInput.objects.select_for_update().get(tenant=tenant, pk=item.pk)
            if current.state == "processing" and current.updated_at == claim_time:
                abort_turn(tenant, chat.pk, item.pk, "turn_failed")
        return True


def _finish(slug, channel_id, input_id, claim_time, resolved, original):
    with transaction.atomic():
        tenant = scope(slug)
        channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)
        item = ChannelInput.objects.select_for_update().get(tenant=tenant, pk=input_id, channel=channel)
        if item.state != "processing" or item.updated_at != claim_time:
            return True
        chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=item.thread.conversation_id)
        if not channel.enabled or item.thread.closed_at:
            return True
        _apply(item, chat, resolved, original)
    return True


def _can_send(row, channel, chat, availability_failure=None):
    msg, thread = row.message, row.thread
    if thread.closed_at or chat.pending_input or not channel.enabled:
        return False
    if msg.author == "assistant":
        if chat.mode != "auto" or Message.objects.filter(
                tenant_id=channel.tenant_id, conversation=chat, case_number=msg.case_number,
                seq__gt=msg.seq).exists():
            return False
        if ChannelInput.objects.filter(tenant_id=channel.tenant_id, channel=channel, sender=thread.sender,
                                       state__in=["queued", "processing", "review"], public=False).exists():
            return False
        event_id = msg.event_id.split("/", 1)[0]
        item = ChannelInput.objects.filter(tenant_id=channel.tenant_id, thread=thread, pk=event_id).first()
        trace = Audit.objects.filter(tenant_id=channel.tenant_id, topic="case.command",
                                     payload__channel_input=event_id).first()
        if (not item or not trace or not item.case_id or item.case.number != msg.case_number
                or trace.payload.get("case") != str(item.case_id)):
            return False
        if "consultation" in trace.payload:
            from ..core.consultation import resolve as guide
            from ..core.common import digest
            from ..studio import current
            info = trace.payload["consultation"]
            ref = str(info.get("field"))+"@"+str(info.get("language"))
            source = guide(chat.version.config.get("assistant",{}),ref)
            if (not source or msg.body != source[2] or digest(msg.body) != info.get("body_digest")
                    or info.get("profile_digest") != chat.version.digest
                    or info.get("version") != str(chat.version_id)
                    or current(chat.tenant,chat.version).pk != chat.version_id):
                return False
        if "availability" in trace.payload:
            from ..guest_availability import delivery_current
            if not delivery_current(chat.tenant,chat.version,trace.payload["availability"],msg.body,timezone.now()):
                if availability_failure is not None:
                    availability_failure.append(item.case_id)
                return False
        if "knowledge" in trace.payload:
            from ..knowledge import lookup, mixed_answer
            from ..core.common import digest
            text = groups.content(item)[0]
            if trace.payload.get("mixed_knowledge"):
                spans = trace.payload.get("interpretation", {}).get("spans")
                answer = mixed_answer(chat, text, spans)
                if (not answer or answer[1] != trace.payload["knowledge"]
                        or not msg.body.startswith(answer[0] + "\n")
                        or digest(msg.body[len(answer[0]) + 1:]) != trace.payload.get("mixed_body_digest")):
                    return False
            elif lookup(chat, text) != (msg.body, trace.payload["knowledge"]):
                return False
        if chat.version.config["profile"]["schema_version"] == 1:
            from ..extensions.sales_flow import delivery_allowed
            if not delivery_allowed(chat, msg, trace.payload):
                return False
        prior = trace.payload.get("origin", {})
        if fingerprint(resolve(item)) != fingerprint(prior):
            return False
    elif msg.author != "employee" or chat.mode != "human" or chat.owner_id != msg.employee_id:
        return False
    elif not Membership.objects.filter(tenant_id=channel.tenant_id, pk=msg.employee_id,
                                       enabled=True, user__is_active=True).exists():
        return False
    if channel.provider in ("instagram", "whatsapp"):
        from django.db.models import CharField, Value
        from django.db.models.functions import Cast, Coalesce, Concat

        now = timezone.now()
        recent = ChannelInput.objects.filter(tenant_id=channel.tenant_id, channel=channel, thread=thread,
                                             sender=thread.sender, public=False, kind="message",
                                             occurred_at__lte=now, occurred_at__gt=now - timedelta(hours=24))
        if recent.filter(state="done").exists():
            return True
        # Recovery may mark interpretation failed after the customer's message was committed.
        # Only that durable input can open the original reply window for a human.
        if msg.author != "employee":
            return False
        head = Coalesce(OuterRef("group_head_id"), OuterRef("pk"))
        saved = Message.objects.filter(tenant_id=channel.tenant_id, conversation=chat, author="client",
                                       event_id=Concat(Cast(head, CharField()), Value("/client")))
        return recent.filter(state="failed").filter(Exists(saved)).exists()
    return True


def expire_sending(rows):
    """Call under the channel lock. Age alone can never prove non-delivery."""
    now = timezone.now()
    return rows.filter(state="sending", updated_at__lt=now - timedelta(minutes=2)).update(
        state="unknown", updated_at=now)


def deliver_one(slug, channel_id):
    from . import transport
    with transaction.atomic():
        tenant = scope(slug)
        channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id, enabled=True)
        if setting(channel, "ALLOW_SEND") != "1" or not setting(channel, "TOKEN"):
            raise ValueError("outbound_disabled")
        rows = ChannelDelivery.objects.filter(tenant=tenant, thread__channel=channel)
        expire_sending(rows)
        busy = rows.filter(thread_id=OuterRef("thread_id"), state__in=("sending", "unknown"))
        # An unassigned or in-flight input may belong to either case. Delay
        # dispatch for this peer until we can check supersession within its case.
        intake = ChannelInput.objects.filter(tenant=tenant, channel=channel, sender=OuterRef("thread__sender"),
                                             public=False, state__in=("queued", "processing", "review"))
        row = (rows.select_for_update(of=("self",)).filter(state="queued")
               .filter(~Exists(busy), Q(selection_for__isnull=False) | ~Exists(intake))
               .order_by("created_at", "message__seq").first())
        if not row:
            return False
        chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=row.conversation_id)
        availability_failure=[]
        if row.selection_for_id:
            body = choices.prompt(row, channel, chat)
        else:
            body = row.message.body if _can_send(row, channel, chat, availability_failure) else None
        if availability_failure and chat.mode=="auto":
            # The stale concierge delivery is proven to be the current command: the
            # earlier guards checked owner, case, no newer input, and channel enabled.
            # Queue the conversation for staff, never reinterpret or send old stock.
            from uuid import uuid4
            case=chat.cases.select_for_update().get(tenant=tenant,pk=availability_failure[0])
            turn=turn_class(chat.version.config)(chat,None,{"action":"handoff","event_id":str(uuid4())},case=case)
            turn.manual_reason="inventory_delivery_stale"
            turn.run()
        if not body:
            row.state = "cancelled"
            row.save(update_fields=["state", "updated_at"])
            return True
        row.state = "sending"
        row.save(update_fields=["state", "updated_at"])
        args = dict(provider=channel.provider, account=channel.account, recipient=row.thread.sender,
                    version=setting(channel, "VERSION"), text=body, token=setting(channel, "TOKEN"))
    try:
        output = transport.send(**args)
        new_state = "sent"
    except transport.Rejected:
        new_state, output = "failed", ""
    except transport.Unknown:
        new_state, output = "unknown", ""
    with transaction.atomic():
        tenant = scope(slug)
        # Serialize automatic receipts and manual reconciliation in the same order.
        Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)
        thread = ChannelDelivery.objects.filter(tenant=tenant, thread_id=row.thread_id)
        if new_state == "sent" and (not output or thread.exclude(pk=row.pk).filter(
                state="sent", external_id=output).exists()):
            new_state, output = "unknown", ""
        thread.filter(pk=row.pk, state="sending").update(
            state=new_state, external_id=output, updated_at=timezone.now())
    return True

