"""Resolve a case under a locked conversation, before interpreting any free text."""
from django.conf import settings
from django.core.exceptions import PermissionDenied

from architecture.profiles.validator import keys, require
from .core.common import Conflict, digest
from .models import Audit, Case, Message, Outbox
from .registry import turn_class
from .workflow import canonical_id, closed_at, status


class SelectionRequired(Conflict):
    def __init__(self, rows):
        super().__init__("case_required")
        self.choices = index(rows.order_by("number"))


def index(rows):
    return [{"case_id": row.pk, "case_number": row.number, "stage": row.stage,
             "revision": row.revision, "updated_at": row.updated_at} for row in rows]


def select(chat, rows, case_id, data, actor):
    if "reply_to_seq" in data:
        seq = data["reply_to_seq"]
        require(actor is None and data.get("action") == "message" and
                type(seq) is int and 0 < seq < 2**63, "reply_to_seq")
        source = Message.objects.get(tenant_id=chat.tenant_id, conversation=chat, seq=seq, author="assistant")
        selected = rows.get(number=source.case_number)
        if case_id is not None and canonical_id(case_id) != str(selected.pk):
            raise Conflict("case_mismatch")
        return selected
    if case_id is not None:
        return rows.get(pk=canonical_id(case_id))
    # Old callers may retry a previously committed command that predates
    # the split. Only its immutable receipt can supply the omitted case.
    first = list(rows.order_by("number")[:2])
    if not first:
        raise Case.DoesNotExist
    if len(first) == 1 and first[0].number == 1:
        return first[0]
    if data:
        event = canonical_id(data.get("event_id"))
        receipt = Outbox.objects.filter(tenant_id=chat.tenant_id, conversation=chat,
                                        event_key=f"{chat.pk}/{event}").first()
        if receipt:
            if receipt.payload["digest"] != digest([str(actor.pk) if actor else None, data]):
                raise Conflict("event_collision")
            return rows.get(pk=receipt.payload["case"])
        raise SelectionRequired(rows)
    return None


def history(tenant, actor, case):
    from django.db.models import Q
    key = str(case.pk)
    records = Audit.objects.filter(tenant=tenant, topic="case.command").filter(
        Q(payload__case=key) | Q(payload__related_cases__contains=[key])).order_by("-created_at", "-pk")
    changes = list(records.values("actor_id", "payload", "created_at")[:100])
    for record in changes:
        payload = record["payload"]
        if payload["case"] != key:
            # A shared ownership change belongs in this history, but the other
            # case's interpretation, stage and evidence must never cross over.
            record["payload"] = {"scope": "conversation", "action": payload["action"],
                                 "mode": payload["mode"], "event": payload["event"]}
        elif actor.role != "admin":
            payload.pop("related_cases", None)
    return changes


def create(chat, actor, data, thread):
    """Guest declares an independent request. No model call or implicit copy."""
    if actor is not None or thread is not None:
        raise PermissionDenied
    keys(data, {"action", "event_id"}, "new_case")
    event = canonical_id(data["event_id"])
    key = f"{chat.pk}/{event}"
    signature = digest([None, data])
    tenant = chat.tenant
    cases = Case.objects.filter(tenant=tenant, conversation=chat)
    previous = Outbox.objects.filter(tenant=tenant, conversation=chat, event_key=key).first()
    if previous:
        if previous.payload["digest"] != signature:
            raise Conflict("event_collision")
        return {**status(chat, cases.get(pk=previous.payload["case"])), "duplicate": True}
    if Message.objects.filter(tenant=tenant, conversation=chat, event_id=event + "/client").exists():
        raise Conflict("event_collision")
    if closed_at(chat) or chat.mode != "auto":
        raise Conflict("automation_stopped")
    if chat.pending_input:
        raise Conflict("interpretation_pending")
    return allocate(chat, cases, event, key, signature)


def new_empty(chat, cases):
    """Call only while holding the conversation lock."""
    number = cases.order_by("-number").values_list("number", flat=True).first()
    if not number:
        raise Conflict("projection_mismatch")
    if number >= settings.AXON_CASES_PER_CHAT:
        raise Conflict("case_limit")
    version = chat.version
    return cases.create(tenant=chat.tenant, conversation=chat, number=number + 1,
                        stage=turn_class(version.config).initial(version.config))


def allocate(chat, cases, event, key, signature, *, actor=None, reason=None, input_id=None):
    tenant = chat.tenant
    case = new_empty(chat, cases)
    payload = {"case": str(case.pk), "case_number": case.number, "event": event, "action": "new_case",
               "from": None, "to": case.stage, "mode": chat.mode, "revision": 0, "digest": signature}
    if actor:
        payload["action"] = "open_channel_case"
    if input_id:
        payload["input"] = str(input_id)
    Audit.objects.create(tenant=tenant, actor=actor, topic="case.command",
                         payload={**payload, "reason": reason} if actor else payload)
    Outbox.objects.create(tenant=tenant, conversation=chat, epoch=chat.epoch,
                          topic="case.changed", event_key=key, payload=payload)
    return {**status(chat, case), "fields": {}}

