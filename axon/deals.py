"""Internal CRM decisions. Only staff endpoints can advance this independent journal."""
from django.core.exceptions import PermissionDenied
from django.db.models import Case, Exists, F, OuterRef, Subquery, TextField, When
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Coalesce

from architecture.profiles.validator import ID, keys, require, string
from . import aftercare_state
from .core import pipeline
from .core.common import Conflict, digest
from .models import (Audit, CaseEvent, Conversation, DealTransition, Membership, Message,
                     Operation, Outbox)
from .registry import turn_class
from .views import accessible, endpoint, member
from .workflow import canonical_id, guard_input_event


def later_submission():
    return CaseEvent.objects.filter(tenant_id=OuterRef("tenant_id"), case_id=OuterRef("case_id"),
                                    seq__gt=OuterRef("case_revision"), kind__in=("consent", "submit"))


def with_deal_stage(rows):
    """One SQL statement for a page. No mutable copy of the current deal stage."""
    latest = DealTransition.objects.filter(
        tenant_id=OuterRef("tenant_id"), case_id=OuterRef("pk")).order_by("-revision")
    graph = KeyTransform("pipeline", F("conversation__version__config"))
    flagged = latest.annotate(review=Case(When(target_kind="lost", then=Exists(later_submission())),
                                          default=False))
    return rows.annotate(
        deal_stage=Coalesce(Subquery(latest.values("target")[:1]), KeyTextTransform("initial", graph),
                            output_field=TextField()),
        deal_review=Coalesce(Subquery(flagged.values("review")[:1]), False))


def submission_evidence(chat, case, witness):
    """Bind the accepted receipt to its original client action and immutable event."""
    scope = {"tenant_id": chat.tenant_id, "case": case}
    if not witness:
        return None
    record, kind, action, payload = witness
    receipt = Outbox.objects.filter(tenant_id=chat.tenant_id, conversation=chat,
                                    event_key=record.action_key, topic="case.changed").first()
    if (not receipt or not isinstance(receipt.payload, dict)
            or receipt.payload.get("case") != str(case.pk) or receipt.payload.get("action") != action):
        return None
    event = receipt.payload.get("event")
    revision = receipt.payload.get("revision")
    if (type(event) is not str or not event or record.action_key != f"{chat.pk}/{event}"
            or type(revision) is not int or not 0 < revision <= case.revision):
        return None
    stored = CaseEvent.objects.filter(**scope, event_id=f"{event}/{kind}", kind=kind,
                                      seq=revision, payload=payload).first()
    if (not stored or CaseEvent.objects.filter(**scope, seq__gt=revision)
            .exclude(kind__in=("handoff", "take")).exists()):
        return None
    return {"type": "submitted", "record": str(record.pk), "event": str(stored.pk)}


def parse(data):
    keys(data, {"to", "expected_revision", "expected_case_revision", "event_id"}
         | ({"reason"} & data.keys()), "deal")
    string(data["to"], ID, "to")
    for key in ("expected_revision", "expected_case_revision"):
        require(type(data[key]) is int and 0 <= data[key] < 2**63, key)
    if "reason" in data:
        reason = data["reason"]
        require(type(reason) is str and reason.strip() and len(reason) <= 500, "reason")
    return canonical_id(data["event_id"])


def locked_submission(chat, case, actor):
    """Caller holds conversation and case locks. Replay and check the original consent."""
    turn = turn_class(chat.version.config)(chat, actor, case=case)
    turn.state = turn.restore()
    if digest(turn.facts()) != digest(case.fields):
        raise Conflict("projection_mismatch")
    ops = list(Operation.objects.select_for_update().filter(
        tenant_id=chat.tenant_id, case=case).order_by("pk"))
    return ops, submission_evidence(chat, case, turn.submission_record(ops))


class Deal:
    def __init__(self, chat, case, actor):
        self.chat, self.case, self.actor = chat, case, actor
        self.scope = {"tenant_id": chat.tenant_id, "case": case}
        self.graph = chat.version.config["pipeline"]
        self.stages = {stage["id"]: stage for stage in self.graph["stages"]}
        self.journal = DealTransition.objects.filter(**self.scope).order_by("-revision")
        self.last = self.journal.first()
        if self.last and not any(edge["from"] == self.last.source and edge["to"] == self.last.target
                                 for edge in self.graph["transitions"]):
            raise Conflict("projection_mismatch")
        # A deal decision can rely only on facts reproducible from this case's journal.
        ops, self.proof = locked_submission(chat, case, actor)
        active, retired = aftercare_state.restrictions(case)
        self.unresolved = active or any(op.state in ("pending", "unknown") for op in ops)
        self.context = dict(facts=case.fields, submitted=bool(self.proof) and not retired,
                            unresolved=self.unresolved,
                            disputed=set(case.focus.get("recheck", ())), pending=bool(chat.pending_input))

    @property
    def stage(self):
        return self.last.target if self.last else self.graph["initial"]

    @property
    def revision(self):
        return self.last.revision if self.last else 0

    def edges(self):
        return (edge for edge in self.graph["transitions"] if edge["from"] == self.stage)

    def move(self, data):
        event = parse(data)
        guard_input_event(self.chat, event)
        key = f"{self.chat.pk}/{event}"
        signature = digest(["deal.transition", str(self.actor.pk), str(self.case.pk), data])
        prior = Outbox.objects.filter(tenant_id=self.chat.tenant_id, event_key=key).first()
        if prior:
            if prior.topic != "deal.changed" or prior.payload["digest"] != signature:
                raise Conflict("event_collision")
            return {"duplicate": True, "applied_revision": prior.payload["revision"]}
        if Message.objects.filter(tenant_id=self.chat.tenant_id, conversation=self.chat,
                                  event_id=event + "/client").exists():
            raise Conflict("event_collision")
        if data["expected_revision"] != self.revision or data["expected_case_revision"] != self.case.revision:
            raise Conflict("stale_revision")
        edge = next((item for item in self.edges() if item["to"] == data["to"]), None)
        if edge is None:
            raise Conflict("transition_not_allowed")
        if self.actor.role not in edge["roles"]:
            raise PermissionDenied
        require(not edge["reason_required"] or "reason" in data, "reason")
        if error := pipeline.blocked(edge, self.stages[edge["to"]]["kind"], **self.context):
            raise Conflict(error)

        proof = self.proof if edge["evidence"] == "submitted" else {}
        self.last = DealTransition.objects.create(
            **self.scope, actor=self.actor, event_id=event, revision=self.revision + 1,
            case_revision=self.case.revision, source=self.stage, target=edge["to"],
            target_kind=self.stages[edge["to"]]["kind"],
            evidence=proof, reason=data.get("reason", "").strip())
        self.case.save(update_fields=["updated_at"])
        payload = {"case": str(self.case.pk), "event": event, "action": "deal.transition",
                   "from": self.last.source, "to": self.stage, "revision": self.revision,
                   "case_revision": self.case.revision, "version": str(self.chat.version_id),
                   "transition": str(self.last.pk), "digest": signature}
        Audit.objects.create(tenant_id=self.chat.tenant_id, actor=self.actor,
                             topic="deal.transition", payload=payload)
        Outbox.objects.create(tenant_id=self.chat.tenant_id, conversation=self.chat, epoch=self.chat.epoch,
                              topic="deal.changed", event_key=key, payload=payload)
        return {"applied_revision": self.revision}

    def describe(self, before):
        options = pipeline.options(self.graph, self.stage, self.actor.role, **self.context)
        rows = self.journal if before is None else self.journal.filter(revision__lt=before)
        history = list(rows.values("revision", "case_revision", "actor_id", "event_id", "created_at",
                                   "source", "target", "reason", "evidence")[:101])
        stage = self.stages[self.stage]
        # A later submission is a review signal. It cannot reopen a deal by itself.
        review = stage["kind"] == "lost" and self.journal.filter(
            Exists(later_submission()), pk=self.last.pk).exists()
        return {"enabled": True, "case_id": self.case.pk, "stage": self.stage, "title": stage["title"],
                "review_required": "submission_after_loss" if review else None,
                "submission_verified": bool(self.proof),
                "kind": stage["kind"], "revision": self.revision, "case_revision": self.case.revision,
                "version": self.chat.version.number, **options,
                "history": history[:100], "next_before": history[99]["revision"] if len(history) > 100 else None}


@endpoint("GET", "POST")
def detail(request, data, tenant, case_id):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = member(request, tenant)
    before = None
    if request.GET:
        require(request.method == "GET" and set(request.GET) == {"before"}
                and len(request.GET.getlist("before")) == 1, "cursor")
        before = int(request.GET["before"])
        require(0 < before < 2**63, "cursor")
    chat_id = accessible(tenant, actor).values_list("conversation_id", flat=True).get(pk=case_id)
    # Same order as message processing. Never lock a channel after its conversation.
    chat = Conversation.objects.select_for_update().get(tenant=tenant, pk=chat_id)
    case = accessible(tenant, actor).select_for_update().get(pk=case_id, conversation=chat)
    configured = "pipeline" in chat.version.config
    deal = Deal(chat, case, actor) if configured else None
    # Membership is read-only for the application. Recheck after all potentially
    # blocking row locks, including operations under reconciliation.
    if not Membership.objects.filter(tenant=tenant, pk=actor.pk, enabled=True,
                                     role=actor.role, user=request.user, user__is_active=True).exists():
        raise PermissionDenied
    if case.assignee_id != chat.owner_id:
        raise Conflict("projection_mismatch")
    if not configured:
        if request.method == "POST":
            raise Conflict("pipeline_disabled")
        return {"enabled": False, "case_id": case.pk, "version": chat.version.number}
    result = deal.move(data) if request.method == "POST" else {}
    return {**deal.describe(before), **result}

