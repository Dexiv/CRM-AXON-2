"""One private, case-neutral routing question per held input. No language interpretation."""
import re
import secrets
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Min
from django.utils import timezone

from ..core.common import digest
from ..models import Audit, ChannelDelivery, ChannelInput, Conversation, Message
from .context import refers_to_closed_thread
from .http import external_key

LIFETIME = timedelta(minutes=10)
MAX_CASES = 5
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE = re.compile(r"AX-[A-Z2-9]{6}", re.ASCII | re.IGNORECASE)


def _options(channel, chat, item):
    """Re-evaluated at issue, dispatch and selection, with channel and chat locked."""
    now = timezone.now()
    if (not channel.guest_choices or not channel.enabled or chat.mode != "auto" or chat.pending_input
            or item.state != "review" or item.review_followup or item.case_id or item.public or item.refs
            or not item.body.strip()
            or item.kind != "message" or item.thread.closed_at or item.thread.conversation_id != chat.pk
            or not item.occurred_at or not now - LIFETIME < item.occurred_at <= item.created_at <= now
            or refers_to_closed_thread(item)):
        return None
    cases = list(chat.cases.filter(tenant_id=channel.tenant_id).order_by("number")[:MAX_CASES + 1])
    if not 2 <= len(cases) <= MAX_CASES or any(case.assignee_id for case in cases):
        return None
    history = Message.objects.filter(tenant_id=channel.tenant_id, conversation=chat)
    last = history.order_by("-seq").values_list("seq", flat=True).first()
    snapshot = digest([str(item.pk), channel.choice_epoch, chat.epoch, last,
                       [[str(c.pk), c.number, c.revision, c.updated_at.isoformat()] for c in cases]])
    return snapshot, cases


def _alone(channel, item):
    waiting = ChannelInput.objects.filter(
        tenant_id=channel.tenant_id, channel=channel, sender=item.sender, public=False,
        state__in=("queued", "processing", "review")).exclude(pk=item.pk)
    deliveries = ChannelDelivery.objects.filter(
        tenant_id=channel.tenant_id, thread=item.thread,
        state__in=("queued", "sending", "unknown")).exclude(selection_for=item)
    return not waiting.exists() and not deliveries.exists()


def annotate_review(channel, events):
    """One lookup per inbox page. Delivery evidence alone does not authorize a selection."""
    held = {event["id"]: event for event in events if event["state"] == "review"}
    if not held:
        return
    rows = ChannelDelivery.objects.filter(tenant_id=channel.tenant_id, thread__channel=channel,
                                          selection_for_id__in=held)
    for pk, item_id, state, epoch in rows.values_list("pk", "selection_for_id", "state", "selection__epoch"):
        event = held[item_id]
        event["guest_choice"] = {"delivery_id": pk, "delivery_state": state,
                                 "expires_at": event["occurred_at"] + LIFETIME,
                                 "revoked": epoch != channel.choice_epoch}


def offer(channel, chat, item):
    options = _options(channel, chat, item)
    if not options or not _alone(channel, item):
        return
    snapshot, cases = options
    codes = {}
    for case in cases:
        code = "AX-" + "".join(secrets.choice(ALPHABET) for _ in range(6))
        if code in codes:
            return  # even a random collision must never merge two options
        codes[code] = str(case.pk)
    ChannelDelivery.objects.create(
        tenant_id=channel.tenant_id, thread=item.thread, conversation=chat, selection_for=item,
        selection={"snapshot": snapshot, "codes": codes, "epoch": channel.choice_epoch})


def prompt(row, channel, chat):
    item = row.selection_for
    options = _options(channel, chat, item)
    if not options or row.selection.get("snapshot") != options[0] or not _alone(channel, item):
        return None
    codes = {value: key for key, value in row.selection["codes"].items()}
    # No prior text, field values, internal IDs or unverified business facts in the question.
    zone = ZoneInfo(chat.version.config["profile"].get("timezone", settings.TIME_ZONE))
    prior = ChannelInput.objects.filter(tenant_id=channel.tenant_id, thread=item.thread,
                                        case__isnull=False, state="done")
    starts = dict(prior.values("case_id").annotate(first=Min("occurred_at")).values_list("case_id", "first"))
    lines = ["К какой заявке относится ваше сообщение?"]
    for case in options[1]:
        start = starts.get(case.pk)
        label = "время неизвестно" if case.pk in starts else "без сообщений"
        if start:
            label = f"первое сообщение {start.astimezone(zone):%d.%m в %H:%M:%S}"
        lines.append(f"№{case.number} ({label}) — {codes[str(case.pk)]}")
    until = (item.occurred_at + LIFETIME).astimezone(zone)
    lines.append(f"Нажмите «Ответить» на это сообщение и отправьте только код до {until:%H:%M:%S} ({zone.key}).")
    return "\n".join(lines)


def consume(channel, control, plain_text):
    """Authenticated intake under the channel lock. Never reinterpret a stale vote as a turn."""
    token = control.body.strip()
    # Free-form replies, including requests for help, stay visible in the inbox.
    # Without a case-bound parent the worker will park them for staff review.
    if not CODE.fullmatch(token):
        return
    keys = [ref["key"] for ref in control.refs if ref["kind"] == "message" and ref["key"]]
    prompts = ChannelDelivery.objects.filter(tenant_id=channel.tenant_id, thread__channel=channel,
                                              thread__sender=control.sender, selection_for__isnull=False)
    receipts = list(prompts.filter(state="sent", external_id__in=keys)
                    .select_related("thread")[:2]) if keys else []
    # Do not reserve arbitrary product identifiers that merely resemble an AXON code.
    if not receipts and not prompts.filter(selection__codes__has_key=token.upper()).exists():
        return
    row = receipts[0] if len(receipts) == 1 else None
    control.state = "control"
    control.thread = row.thread if row else None
    control.save(update_fields=["thread", "state", "updated_at"])
    # The provider timestamp has second precision. Fail closed on an uncertain
    # same-second reply, just as for replies to regular assistant questions.
    if (not row or not plain_text or len(control.refs) != 1 or row.thread.closed_at
            or not control.occurred_at or not row.updated_at <= control.occurred_at <= control.created_at
            or refers_to_closed_thread(control)):
        return
    target = row.selection["codes"].get(token.upper())
    if not target or ChannelInput.objects.filter(tenant_id=channel.tenant_id, channel=channel,
            external_id=external_key(channel, control.sender, row.external_id)).exists():
        return
    return control, row, target


def resolve_batch(channel, selections):
    # Persist the complete envelope before trusting any of its selections.
    # Two different votes for the same question require staff review.
    by_question = {}
    for control, row, target in selections:
        by_question.setdefault(row.pk, {})[target] = (control, row, target)
    for votes in by_question.values():
        if len(votes) == 1:
            _assign(channel, *next(iter(votes.values())))


def _assign(channel, control, row, target):
    from .attention import clear
    item = ChannelInput.objects.select_for_update().get(tenant_id=channel.tenant_id, channel=channel,
        thread=row.thread, sender=control.sender, pk=row.selection_for_id)
    chat = Conversation.objects.select_for_update().get(tenant_id=channel.tenant_id, pk=row.conversation_id)
    options = _options(channel, chat, item)
    if not options or row.selection["snapshot"] != options[0] or not _alone(channel, item):
        return
    case = next((c for c in options[1] if str(c.pk) == target), None)
    if not case:
        return
    item.case, item.state = case, "queued"
    item.save(update_fields=["case", "state", "updated_at"])
    clear(item)
    Audit.objects.create(tenant_id=channel.tenant_id, topic="channel.guest_routed",
        payload={"channel": str(channel.pk), "delivery": str(row.pk), "input": str(item.pk),
                 "control": str(control.pk), "case": target, "case_number": case.number})
