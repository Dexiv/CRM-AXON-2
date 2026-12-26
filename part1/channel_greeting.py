"""The bot's greeting on Telegram /start, answered inside part 1 without a model call (plan, decision 1 b).

AXON 0.77 treats `/start` as ordinary guest text. Until the partner adds commands to the core, the part 1
channel loop (stand_channels.ChannelLoop) looks at the input the core worker would take next and, for a
/start of an assistant-led thread, answers it itself:
1. under the core's lock order (channel, then the input, then the conversation) it finds or creates the
   thread, conversation and case #1 exactly as the core worker does (axon.channels.worker._thread);
2. the guest's `/start` and the greeting are written as the conversation's messages with the core's
   Turn.message (event `<input>/client` and `<input>/assistant`, as the worker names them), and the input
   is completed, so the CRM history shows both and no model is called;
3. the greeting is sent once with the core's transport (axon.channels.transport.send) and recorded as a
   ChannelDelivery with the core's states: `sending` is written with the message, the provider call runs
   outside the transaction, the receipt is written under the channel lock as deliver_one does. The core's
   deliver_one would refuse this row (it only sends assistant replies backed by a model turn trace), so
   the row is never left `queued`; with sending not configured no delivery row is made.

The text is a per-channel setting kept as append-only audit records (topic part1.channel_greeting); the
newest record is the current text, the default is used until an administrator changes it.
"""
import re

from architecture.profiles.validator import keys, require

TOPIC = "part1.channel_greeting"
SENT_TOPIC = "part1.channel_greeting_sent"
PLACEHOLDER = "{организация}"
DEFAULT_TEXT = (f"Здравствуйте! Я ИИ-ассистент {PLACEHOLDER}. Помогу подобрать номер и рассчитать стоимость. "
                "Чем могу помочь?")
LIMIT = 1000
TELEGRAM_LIMIT = 4096
CHANGES = 200
GREETED, CORE, EMPTY = "greeted", "core", "empty"
START = re.compile(r"/start(?:@[A-Za-z0-9_]{1,64})?(?: [A-Za-z0-9_-]{1,64})?")


def is_start(body: object) -> bool:
    """Telegram's /start, optionally addressed to the bot and with a deep-link payload (up to 64 characters)."""
    return type(body) is str and START.fullmatch(body.strip()) is not None


def eligible(item) -> bool:
    """A fresh private text input that nothing has bound yet: the only kind the greeting may answer."""
    return (item.state == "queued" and item.case_id is None and item.thread_id is None and item.kind == "message"
            and not item.refs
            and item.group_head_id is None and not item.public and is_start(item.body))


def clean_greeting(value: object) -> str:
    require(type(value) is str, "text")
    text = value.strip()
    require(0 < len(text) <= LIMIT and all(ch.isprintable() or ch == "\n" for ch in text), "text")
    return text


def render(text: str, organization: str) -> str:
    """Only the placeholder is replaced (no str.format: braces in the text stay as typed)."""
    return text.replace(PLACEHOLDER, organization)[:TELEGRAM_LIMIT]


def change_allowed(text: str, current: str, count: int) -> None:
    from axon.core.common import Conflict
    if text == current:
        raise Conflict("greeting_unchanged")
    if count >= CHANGES:
        raise Conflict("greeting_limit")


# Server side.

def _records(tenant, channel_id):
    from axon.models import Audit
    return Audit.objects.filter(tenant=tenant, topic=TOPIC, payload__channel=str(channel_id))


def _latest(records):
    from django.db.models import F
    # Old records have no sequence and retain their previous ordering. New
    # records are sequenced under the channel lock, independent of wall clocks.
    return records.order_by(F("payload__sequence").desc(nulls_last=True), "-created_at", "-id").first()


def current_text(tenant, channel_id) -> str:
    record = _latest(_records(tenant, channel_id))
    return record.payload["text"] if record else DEFAULT_TEXT


def describe(tenant, channel, actor) -> dict:
    from axon.channels.config_revision import token
    records = _records(tenant, channel.pk)
    record = _latest(records.select_related("actor__user"))
    text = record.payload["text"] if record else DEFAULT_TEXT
    # Both reads happen with the authoritative channel row locked; the record
    # cap bounds the count and immutable history prevents ABA on the same text.
    revision = token(channel, actor, "greeting", [records.count(), str(record.pk) if record else DEFAULT_TEXT])
    return {"channel_id": channel.pk, "text": text, "default": record is None, "placeholder": PLACEHOLDER,
            "preview": render(text, tenant.name), "limit": LIMIT,
            "updated_at": record.created_at if record else None,
            "author": record.actor.user.username if record and record.actor_id else None,
            "revision": revision}


def greeting(request, data, tenant, channel_id) -> dict:
    """Admin-only. A supplied expected_revision is compared under the channel lock."""
    from django.core.exceptions import PermissionDenied
    from axon import views
    from axon.channels.config_revision import expected
    from axon.models import Audit, Channel
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant, admin=True)
    channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)
    snapshot = describe(tenant, channel, actor)
    if request.method == "GET":
        return snapshot
    keys(data, {"text"} | (data.keys() & {"expected_revision"}), "greeting")
    expected(data, snapshot["revision"], "stale_channel_greeting")
    text = clean_greeting(data["text"])
    count = _records(tenant, channel.pk).count()
    change_allowed(text, snapshot["text"], count)
    Audit.objects.create(tenant=tenant, actor=actor, topic=TOPIC,
                         payload={"channel": str(channel.pk), "text": text, "sequence": count + 1})
    return describe(tenant, channel, actor)

def _open_thread(tenant, channel, item):
    """The thread the core worker would use, or None when the core must handle this input itself."""
    from axon.models import ChannelThread, Conversation
    from axon.channels import worker
    existing = ChannelThread.objects.filter(tenant=tenant, channel=channel, sender=item.sender,
                                            closed_at__isnull=True).first()
    if existing:
        chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=existing.conversation_id)
        # Only an assistant-led conversation with one case and no turn in flight: else the core decides.
        if chat.mode != "auto" or chat.pending_input or chat.cases.filter(tenant=tenant).count() != 1:
            return None, None
        return existing, chat
    thread = worker._thread(channel, item)  # creates the guest, conversation and case #1 as the worker does
    return thread, Conversation.objects.select_for_update().get(tenant=tenant, pk=thread.conversation_id)


def _write(tenant, channel, item, thread, chat):
    """The guest's /start and the greeting as messages; the input completed. Returns the greeting message."""
    from axon.models import Audit, Message
    from axon.registry import turn_class
    case = chat.cases.get(tenant=tenant)
    event = str(item.pk)
    turn = turn_class(chat.version.config)(chat, None, {"action": "greeting", "event_id": event}, case=case)
    turn.event_id, turn.action = event, "greeting"
    text = render(current_text(tenant, channel.pk), tenant.name)
    turn.message("client", item.body)
    turn.message("assistant", text)
    item.thread, item.case, item.state = thread, case, "done"
    item.save(update_fields=["thread", "case", "state", "updated_at"])
    message = Message.objects.get(tenant=tenant, conversation=chat, event_id=event + "/assistant")
    Audit.objects.create(tenant=tenant, actor=None, topic=SENT_TOPIC, payload={
        "channel": str(channel.pk), "input": event, "chat": str(chat.pk), "case": str(case.pk), "seq": message.seq})
    return message


def handle_next(slug: str, channel_id) -> str:
    """Answer the next queued input of the channel if it is a /start (GREETED); CORE leaves that input to
    the core worker; EMPTY: nothing is ready."""
    from django.db import transaction
    from axon.channels import worker
    from axon.channels.http import scope, setting
    from axon.models import Channel, ChannelDelivery
    with transaction.atomic():
        tenant = scope(slug)
        channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id, enabled=True)
        item = worker._next(channel)
        if item is None:
            return EMPTY
        if channel.provider != "telegram" or not eligible(item):
            return CORE
        thread, chat = _open_thread(tenant, channel, item)
        if thread is None:
            return CORE
        message = _write(tenant, channel, item, thread, chat)
        if setting(channel, "ALLOW_SEND") != "1" or not setting(channel, "TOKEN"):
            return GREETED
        row = ChannelDelivery.objects.create(tenant=tenant, thread=thread, conversation=chat, message=message,
                                             state="sending")
        args = dict(provider=channel.provider, account=channel.account, recipient=thread.sender,
                    version=setting(channel, "VERSION"), text=message.body, token=setting(channel, "TOKEN"))
    _send(slug, channel_id, row, args)
    return GREETED


def _send(slug, channel_id, row, args) -> None:
    """One provider call outside any transaction; the receipt as the core's deliver_one records it."""
    from django.db import transaction
    from django.utils import timezone
    from axon.channels import transport
    from axon.channels.http import scope
    from axon.models import Channel, ChannelDelivery
    try:
        output, state = transport.send(**args), "sent"
    except transport.Rejected:
        output, state = "", "failed"
    except transport.Unknown:
        output, state = "", "unknown"
    with transaction.atomic():
        tenant = scope(slug)
        Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id)
        rows = ChannelDelivery.objects.filter(tenant=tenant, thread_id=row.thread_id)
        if state == "sent" and (not output or rows.exclude(pk=row.pk).filter(state="sent", external_id=output).exists()):
            output, state = "", "unknown"
        rows.filter(pk=row.pk, state="sending").update(state=state, external_id=output, updated_at=timezone.now())
