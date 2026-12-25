"""Administrative decisions on an accepted request. Never authorizes a provider write."""
import re
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone

from architecture.profiles.validator import keys, require
from .core.common import Conflict, digest
from .deals import locked_submission
from .models import (Audit, Case, Conversation, DealTransition, Membership, Message, Offer,
                     Operation, Outbox)
from .views import endpoint, member
from .workflow import canonical_id, closed_at, guard_input_event

REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
TOPIC = "confirmation.changed"
STALL = timedelta(minutes=15)


def reference(source, value):
    require(type(source) is str and REFERENCE.fullmatch(source)
            and type(value) is str and REFERENCE.fullmatch(value), "reference")
    return f"{source}:{value}"


def save_result(op, state, receipt):
    # Only the one named conflict has domain semantics. Other DB errors must roll back.
    try:
        with transaction.atomic():
            op.state, op.receipt = state, receipt
            if op._state.adding:
                op.save(force_insert=True)
            else:
                op.save(update_fields=["state", "receipt"])
    except IntegrityError as error:
        diag = getattr(error.__cause__, "diag", None)
        if getattr(diag, "constraint_name", None) == "axon_confirmation_receipt_once":
            raise Conflict("receipt_already_bound") from error
        raise


class LockedCase:
    """One lock order shared with chat, ownership and CRM. Use inside a tenant transaction."""

    def __init__(self, tenant, case_id, actor_id=None):
        self.tenant = tenant
        chat_id = Case.objects.values_list("conversation_id", flat=True).get(tenant=tenant, pk=case_id)
        self.chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=chat_id)
        self.case = Case.objects.select_for_update().get(tenant=tenant, conversation=self.chat, pk=case_id)
        if self.case.assignee_id != self.chat.owner_id:
            raise Conflict("projection_mismatch")
        self.ops, self.proof = locked_submission(self.chat, self.case, None)
        self.deal = DealTransition.objects.filter(tenant=tenant, case=self.case).order_by("-revision").first()
        self.actor = None
        if actor_id is not None:
            self.actor = Membership.objects.filter(tenant=tenant, pk=actor_id, enabled=True,
                                                   role="admin", user__is_active=True).first()
            if not self.actor:
                raise PermissionDenied
        self.request = next((op for op in self.ops if op.kind == "request" and self.proof
                             and self.proof["record"] == str(op.pk)), None)
        self.confirmations = [op for op in self.ops if op.kind in ("reserve", "manual_confirm")]

    @property
    def revision(self):
        return self.deal.revision if self.deal else 0

    def describe(self):
        return dict(case_id=self.case.pk, case_revision=self.case.revision, deal_revision=self.revision,
                    submitted=bool(self.request), offer_id=self.request.offer_id if self.request else None,
                    simulation=self.request.offer.evidence.get("source") == "fixture" if self.request else None,
                    operations=[dict(id=op.pk, state=op.state, kind=op.kind, offer_id=op.offer_id)
                                for op in self.confirmations])

    def accepted(self, offer_id):
        if (not self.request or self.case.stage != "requested"
                or str(self.request.offer_id) != offer_id):
            raise Conflict("accepted_offer_required")
        return Offer.objects.get(tenant=self.tenant, case=self.case, pk=offer_id)

    def command(self, data, action):
        event = canonical_id(data["event_id"])
        guard_input_event(self.chat, event)
        key = f"{self.chat.pk}/{event}"
        signature = digest([action, str(self.actor.pk), str(self.case.pk), data])
        prior = Outbox.objects.filter(tenant=self.tenant, event_key=key).first()
        if prior:
            if prior.topic != TOPIC or prior.payload.get("digest") != signature:
                raise Conflict("event_collision")
            return key, signature, prior.payload["operation"]
        if Message.objects.filter(tenant=self.tenant, conversation=self.chat,
                                  event_id=event + "/client").exists():
            raise Conflict("event_collision")
        if any(type(data[k]) is not int or data[k] < 0 for k in
               ("expected_case_revision", "expected_deal_revision")):
            raise ValueError("revision")
        if (data["expected_case_revision"] != self.case.revision
                or data["expected_deal_revision"] != self.revision):
            raise Conflict("stale_revision")
        if self.chat.pending_input:
            raise Conflict("interpretation_pending")
        return key, signature, None

    def start_allowed(self):
        from .aftercare_state import available
        available(self.case)
        if closed_at(self.chat) or self.deal and self.deal.target_kind != "open":
            raise Conflict("case_closed")
        if self.confirmations or any(op.state in ("unknown","pending") for op in self.ops):
            raise Conflict("operation_exists")

    def record(self, op, action, key, signature, *, reason=None):
        payload = dict(case=str(self.case.pk), operation=str(op.pk), action=action,
                       offer=str(op.offer_id), state=op.state, digest=signature,
                       case_revision=self.case.revision, deal_revision=self.revision,
                       submission=self.proof["record"], consent=self.proof["event"])
        private = dict(payload, receipt_digest=digest(op.receipt) if op.receipt else None)
        if reason is not None:
            private["reason"] = reason
        Audit.objects.create(tenant=self.tenant, actor=self.actor, topic=action, payload=private)
        Outbox.objects.create(tenant=self.tenant, conversation=self.chat, epoch=self.chat.epoch,
                              topic=TOPIC, event_key=key, payload=payload)
        self.case.save(update_fields=["updated_at"])


def reviewer(request, tenant):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    return member(request, tenant, admin=True)


@endpoint("GET")
def queue(request, data, tenant):
    """Uncertain operations need review, independently of who owns the conversation."""
    reviewer(request, tenant)
    require(set(request.GET) <= {"after"} and len(request.GET.getlist("after")) <= 1, "cursor")
    cutoff = timezone.now() - STALL
    rows = Operation.objects.filter(tenant=tenant, kind="reserve", state__in=("pending", "unknown"))
    if "after" in request.GET:
        rows = rows.filter(pk__gt=canonical_id(request.GET["after"]))
    page = list(rows.order_by("pk").values("id", "case_id", "offer_id", "state", "created_at")[:51])
    for item in page:
        item["review_required"] = item["state"] == "unknown" or item["created_at"] <= cutoff
    return dict(operations=page[:50], after=page[49]["id"] if len(page) > 50 else None)


@endpoint("GET", "POST")
def detail(request, data, tenant, case_id):
    actor = reviewer(request, tenant)
    locked = LockedCase(tenant, case_id, actor.pk)
    if locked.actor.user_id != request.user.pk:
        raise PermissionDenied
    if request.method == "GET":
        return locked.describe()
    action = data.get("action")
    require(action in ("confirm", "resolve", "mark_unknown"), "action")
    fields = {"event_id","action","offer_id","expected_case_revision","expected_deal_revision",
              "reason"}
    extra = {"confirm":{"reference"}, "resolve":{"reference","operation_id","outcome"},
             "mark_unknown":{"operation_id"}}
    keys(data, fields | extra[action], "confirmation")
    reason = data["reason"]
    require(type(reason) is str and reason.strip() and len(reason) <= 500, "reason")
    topic = "confirmation." + action
    key, signature, prior = locked.command(data, topic)
    if prior:
        return dict(locked.describe(), duplicate=True, operation_id=prior)
    offer = locked.accepted(canonical_id(data["offer_id"]))
    if offer.evidence.get("source") == "fixture" and not (settings.LOCAL and settings.AXON_FIXTURES):
        raise PermissionDenied
    receipt = "" if action == "mark_unknown" else reference(offer.evidence.get("source"), data["reference"])
    if action == "confirm":
        locked.start_allowed()
        op = Operation(tenant=tenant, case=locked.case, offer=offer, action_key=key, kind="manual_confirm")
        outcome = "succeeded"
    else:
        oid = canonical_id(data["operation_id"])
        op = next((o for o in locked.confirmations if str(o.pk) == oid), None)
        if not op or op.kind != "reserve" or op.offer_id != offer.pk:
            raise Conflict("unresolved_operation_required")
        if action == "mark_unknown":
            if op.state != "pending" or timezone.now() < op.created_at + STALL:
                raise Conflict("not_stalled")
            outcome = "unknown"
        else:
            if op.state != "unknown":
                raise Conflict("unresolved_operation_required")
            outcome = data["outcome"]
            require(outcome in ("succeeded", "failed"), "outcome")
    save_result(op, outcome, receipt)
    if action == "confirm":
        locked.confirmations.append(op)
    locked.record(op, topic, key, signature, reason=reason.strip())
    return dict(locked.describe(), operation_id=op.pk, duplicate=False)
