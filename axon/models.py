"""Shared AXON storage. PostgreSQL-specific integrity and RLS in migration 0002."""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q


def fk(model, **options):
    return models.ForeignKey(model, on_delete=models.PROTECT, related_name="+", **options)


def scoped(*constraints):
    # Required as target keys for the composite, cross-organization FK checks.
    return [
        models.UniqueConstraint(fields=["tenant", "id"], name="%(app_label)s_%(class)s_scope"),
        *constraints,
    ]


class Record(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class Organization(Record):
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=100, unique=True)
    enabled = models.BooleanField(default=True)


class TenantRecord(Record):
    tenant = fk(Organization)

    class Meta:
        abstract = True


class Membership(TenantRecord):
    user = fk(settings.AUTH_USER_MODEL)
    role = models.CharField(max_length=16)
    enabled = models.BooleanField(default=True)

    class Meta:
        constraints = scoped(
            models.UniqueConstraint(fields=["tenant", "user"], name="axon_member_unique"),
            models.CheckConstraint(condition=Q(role__in=["admin", "employee"]), name="axon_member_role"),
        )


class Profile(TenantRecord):
    code = models.CharField(max_length=64)
    draft = models.JSONField(default=dict)
    draft_revision = models.PositiveBigIntegerField(default=0)
    active = fk("ProfileVersion", null=True, blank=True)

    class Meta:
        constraints = scoped(
            models.UniqueConstraint(fields=["tenant", "code"], name="axon_profile_code"),
        )


class ProfileVersion(TenantRecord):
    profile = fk(Profile)
    number = models.PositiveIntegerField()
    config = models.JSONField()
    digest = models.CharField(max_length=128)
    published_by = fk(Membership)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = scoped(
            models.CheckConstraint(condition=Q(number__gt=0), name="axon_version_positive"),
            models.UniqueConstraint(fields=["tenant", "profile", "number"], name="axon_version_number"),
            models.UniqueConstraint(fields=["tenant", "profile", "id"], name="axon_profile_version_key"),
        )


class KnowledgeEdition(TenantRecord):
    profile = fk(Profile)
    number = models.PositiveIntegerField()
    entries = models.JSONField()
    digest = models.CharField(max_length=128)
    published_by = fk(Membership)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = scoped(
            models.CheckConstraint(condition=Q(number__gt=0), name="axon_knowledge_positive"),
            models.UniqueConstraint(fields=["tenant", "profile", "number"], name="axon_knowledge_number"),
        )


class Customer(TenantRecord):
    name = models.CharField(max_length=200)
    contacts = models.JSONField(default=dict)
    entitlements = models.JSONField(default=list)

    class Meta:
        constraints = scoped()
        indexes = [models.Index(fields=["tenant", "name"], name="axon_customer_name")]


class Conversation(TenantRecord):
    customer = fk(Customer)
    # Local salutation only. None = unknown, empty = explicitly withdrawn.
    preferred_name = models.CharField(max_length=40, blank=True, null=True, editable=False)
    reply_language = models.CharField(max_length=2, blank=True, null=True, editable=False)
    version = fk(ProfileVersion)
    opening_digest = models.CharField(max_length=64, null=True, editable=False)
    opening_browser = models.CharField(max_length=64, null=True, editable=False)
    draft_access_until = models.DateTimeField(null=True, blank=True, editable=False)
    guest_reset_digest = models.CharField(max_length=64, null=True, editable=False)
    mode = models.CharField(max_length=16, default="auto")
    owner = fk(Membership, null=True, blank=True)
    epoch = models.PositiveBigIntegerField(default=0)
    pending_input = models.UUIDField(null=True, blank=True)
    pending_since = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def case(self):
        """Legacy single-case callers must never silently select a sibling."""
        return self.cases.get(tenant_id=self.tenant_id)

    class Meta:
        constraints = scoped(
            models.UniqueConstraint(fields=["tenant", "opening_digest"], condition=Q(opening_digest__isnull=False),
                                    name="axon_opening_unique"),
            models.CheckConstraint(
                condition=Q(opening_digest__isnull=True, opening_browser__isnull=True)
                | Q(opening_digest__isnull=False, opening_browser__isnull=False,
                    opening_digest__regex="^[0-9a-f]{64}$", opening_browser__regex="^[0-9a-f]{64}$"),
                name="axon_opening_pair",
            ),
            models.CheckConstraint(
                condition=Q(mode="human", owner__isnull=False)
                | Q(mode__in=["auto", "waiting"], owner__isnull=True),
                name="axon_mode_owner",
            ),
            models.CheckConstraint(
                condition=Q(pending_input__isnull=True, pending_since__isnull=True)
                | Q(mode="auto", pending_input__isnull=False, pending_since__isnull=False),
                name="axon_pending_auto_pair",
            ),
        )
        indexes = [
            models.Index(fields=["tenant", "mode", "owner", "-created_at"], name="axon_owner_queue"),
            models.Index(fields=["tenant", "customer", "-created_at"], name="axon_chat_history"),
            models.Index(fields=["tenant", "pending_since", "id"],
                         condition=Q(pending_input__isnull=False), name="axon_pending_due"),
        ]


class Case(TenantRecord):
    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT, related_name="cases")
    number = models.PositiveIntegerField(default=1)
    stage = models.CharField(max_length=64, default="intake")
    revision = models.PositiveBigIntegerField(default=0)
    fields = models.JSONField(default=dict)
    focus = models.JSONField(default=dict)
    assignee = fk(Membership, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = scoped(
            models.CheckConstraint(condition=~Q(stage=""), name="axon_stage_required"),
            models.CheckConstraint(condition=Q(number__gt=0), name="axon_case_number_positive"),
            models.UniqueConstraint(fields=["tenant", "conversation", "number"], name="axon_case_number"),
        )
        indexes = [
            models.Index(fields=["tenant", "stage", "assignee", "-updated_at"], name="axon_case_stage"),
            models.Index(fields=["tenant", "-updated_at"], name="axon_case_recent"),
        ]


class Message(TenantRecord):
    conversation = fk(Conversation)
    case_number = models.PositiveIntegerField(default=1)
    command_digest = models.CharField(max_length=64, default="", blank=True)
    seq = models.PositiveBigIntegerField()
    event_id = models.CharField(max_length=256)
    author = models.CharField(max_length=16)
    employee = fk(Membership, null=True, blank=True)
    body = models.CharField(max_length=8000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(seq__gt=0) & ~Q(event_id="") & ~Q(body="")
                & Q(author__in=["client", "assistant", "employee", "system"])
                & (Q(author="employee", employee__isnull=False)
                   | (~Q(author="employee") & Q(employee__isnull=True))),
                name="axon_valid_message",
            ),
            models.UniqueConstraint(fields=["tenant", "conversation", "seq"], name="axon_message_seq"),
            models.UniqueConstraint(fields=["tenant", "conversation", "event_id"], name="axon_message_idem"),
            models.UniqueConstraint(fields=["tenant", "conversation", "id"], name="axon_message_chat_key"),
        ]
        indexes = [models.Index(fields=["tenant", "conversation", "case_number", "seq"],
                                name="axon_message_case_seq")]


class Channel(TenantRecord):
    provider = models.CharField(max_length=16)
    account = models.CharField(max_length=200)
    profile = fk(Profile)
    enabled = models.BooleanField(default=True)
    review_topics = models.BooleanField(default=False)
    guest_choices = models.BooleanField(default=False)
    choice_epoch = models.PositiveBigIntegerField(default=0)
    collect_seconds = models.PositiveSmallIntegerField(default=0)
    # Database-generated on every configuration write (including a no-op).
    config_revision = models.PositiveBigIntegerField(default=0, db_default=0, editable=False)

    class Meta:
        constraints = scoped(
            models.CheckConstraint(
                condition=Q(provider__in=["instagram", "whatsapp", "telegram"]) & Q(account__regex=r"\S"),
                name="axon_channel_account",
            ),
            models.UniqueConstraint(fields=["provider", "account"], name="axon_channel_global_account"),
            models.CheckConstraint(condition=Q(collect_seconds__lte=5), name="axon_collect_window"),
        )


class ChannelThread(TenantRecord):
    channel = fk(Channel)
    sender = models.CharField(max_length=200)
    conversation = models.OneToOneField(Conversation, on_delete=models.PROTECT, related_name="channel_thread")
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = fk(Membership, null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(sender__regex=r"\S"), name="axon_thread_sender"),
            models.CheckConstraint(
                condition=Q(closed_at__isnull=True, closed_by__isnull=True)
                | Q(closed_at__isnull=False, closed_by__isnull=False),
                name="axon_thread_close_pair"),
            models.UniqueConstraint(fields=["tenant", "channel", "sender"],
                                    condition=Q(closed_at__isnull=True), name="axon_thread_active_peer"),
            # Target keys for the inbox (provider identity) and delivery (internal chat).
            models.UniqueConstraint(fields=["tenant", "channel", "sender", "id"], name="axon_thread_input_key"),
            models.UniqueConstraint(fields=["tenant", "conversation", "id"], name="axon_thread_chat_key"),
        ]
        indexes = [
            models.Index(fields=["tenant", "channel", "sender", "-closed_at", "-id"],
                         condition=Q(closed_at__isnull=False), name="axon_thread_history"),
        ]


class ChannelInput(TenantRecord):
    channel = fk(Channel)
    arrival = models.PositiveBigIntegerField(default=0)
    plain_text = models.BooleanField(default=False)
    review_followup = models.BooleanField(default=False)
    group_head = fk("self", null=True, blank=True)
    external_id = models.CharField(max_length=256)
    sender = models.CharField(max_length=200)
    body = models.CharField(max_length=8000, blank=True)
    occurred_at = models.DateTimeField(null=True, blank=True)
    kind = models.CharField(max_length=64)
    refs = models.JSONField(default=list)
    public = models.BooleanField(default=False)
    state = models.CharField(max_length=16, default="queued")
    thread = fk(ChannelThread, null=True, blank=True)
    case = fk(Case, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "channel", "external_id"], name="axon_input_idem"),
            models.UniqueConstraint(fields=["tenant", "thread", "id"], name="axon_input_thread_scope"),
            models.UniqueConstraint(fields=["tenant", "channel", "arrival"], condition=Q(arrival__gt=0),
                                    name="axon_channel_arrival"),
            models.UniqueConstraint(fields=["tenant", "thread", "case", "id"], name="axon_input_group_scope"),
            models.CheckConstraint(
                condition=Q(group_head__isnull=True) | (
                    Q(public=False, plain_text=True, kind="message", thread__isnull=False, case__isnull=False,
                      state__in=["processing", "done", "failed"], refs=[], occurred_at__isnull=False)
                    & ~Q(group_head=F("id"))), name="axon_input_group_valid"),
            models.CheckConstraint(
                condition=Q(state__in=["queued", "processing", "done", "failed", "review", "control"])
                & (~Q(state="control") | Q(public=False, case__isnull=True))
                & (~Q(state="review") | Q(public=False, thread__isnull=False, case__isnull=True))
                & Q(sender__regex=r"\S", external_id__regex=r"\S", kind__regex=r"\S"),
                name="axon_input_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "created_at", "id"], condition=Q(state="queued"),
                         name="axon_input_ready"),
            models.Index(fields=["tenant", "updated_at", "id"], condition=Q(state="processing"),
                         name="axon_input_busy"),
            models.Index(fields=["tenant", "channel", "sender", "created_at", "id"],
                         condition=Q(state__in=["queued", "processing", "review"]), name="axon_input_peer_order"),
        ]


class ChannelSource(TenantRecord):
    channel = fk(Channel)
    kind = models.CharField(max_length=64)
    key = models.CharField(max_length=256)
    summary = models.CharField(max_length=2000)
    expires_at = models.DateTimeField(null=True, blank=True)
    approved_by = fk(Membership)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "channel", "kind", "key"], name="axon_source_key"),
            models.CheckConstraint(
                condition=Q(kind__regex=r"\S", key__regex=r"\S", summary__regex=r"\S"),
                name="axon_source_valid",
            ),
        ]


class ChannelDelivery(TenantRecord):
    thread = fk(ChannelThread)
    conversation = fk(Conversation)
    message = fk(Message, null=True, blank=True)
    selection_for = fk(ChannelInput, null=True, blank=True)
    selection = models.JSONField(default=dict, blank=True)
    state = models.CharField(max_length=16, default="queued")
    external_id = models.CharField(max_length=256, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "message"], name="axon_delivery_once"),
            models.UniqueConstraint(fields=["tenant", "selection_for"], name="axon_selection_once"),
            models.CheckConstraint(
                condition=Q(message__isnull=False, selection_for__isnull=True, selection={})
                | (Q(message__isnull=True, selection_for__isnull=False) & ~Q(selection={})),
                name="axon_delivery_target",
            ),
            models.UniqueConstraint(fields=["tenant", "thread", "external_id"],
                                    condition=Q(state="sent") & ~Q(external_id=""),
                                    name="axon_thread_receipt"),
            models.CheckConstraint(
                condition=Q(state__in=["queued", "sending", "sent", "unknown", "failed", "cancelled"]),
                name="axon_delivery_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "created_at", "id"], condition=Q(state="queued"),
                         name="axon_delivery_ready"),
            models.Index(fields=["tenant", "updated_at", "id"], condition=Q(state="sending"),
                         name="axon_delivery_busy"),
        ]


class CaseEvent(TenantRecord):
    case = fk(Case)
    seq = models.PositiveBigIntegerField()
    event_id = models.CharField(max_length=128)
    kind = models.CharField(max_length=32)
    payload = models.JSONField()
    recorded_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(seq__gt=0) & ~Q(event_id="") & ~Q(kind=""), name="axon_valid_case_event"
            ),
            models.UniqueConstraint(fields=["tenant", "case", "seq"], name="axon_event_seq"),
            models.UniqueConstraint(fields=["tenant", "case", "event_id"], name="axon_event_idem"),
        ]


class DealTransition(TenantRecord):
    """Append-only staff decisions. The last revision is the current CRM stage."""
    case = fk(Case)
    actor = fk(Membership)
    event_id = models.UUIDField()
    revision = models.PositiveBigIntegerField()
    case_revision = models.PositiveBigIntegerField()
    source = models.CharField(max_length=48)
    target = models.CharField(max_length=48)
    target_kind = models.CharField(max_length=16)
    reason = models.CharField(max_length=500, blank=True)
    evidence = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "case", "revision"], name="axon_deal_revision"),
            models.UniqueConstraint(fields=["tenant", "case", "event_id"], name="axon_deal_event"),
            models.CheckConstraint(condition=Q(revision__gt=0) & ~Q(source=F("target"))
                                   & ~Q(source="") & ~Q(target=""), name="axon_deal_move"),
        ]


class Submission(TenantRecord):
    """An accepted local request. No dependency on an offer or a pricing policy."""
    case = fk(Case)
    action_key = models.CharField(max_length=256)
    snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(action_key__regex=r"\S"), name="axon_submission_key_required"),
            models.UniqueConstraint(fields=["tenant", "case"], name="axon_submission_case_once"),
            models.UniqueConstraint(fields=["tenant", "action_key"], name="axon_submission_key_once"),
        ]


class Offer(TenantRecord):
    case = fk(Case)
    evidence = models.JSONField()
    total = models.DecimalField(max_digits=18, decimal_places=2)
    currency = models.CharField(max_length=3)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "case", "id"], name="axon_offer_case_key"),
            models.CheckConstraint(
                condition=Q(total__gte=0, total__lt=10**16) & Q(currency__regex=r"^[A-Z]{3}$")
                & Q(expires_at__gt=F("created_at")),
                name="axon_valid_quote",
            ),
        ]
        indexes = [models.Index(fields=["tenant", "case", "-created_at"], name="axon_quote_recent")]


class RequestReading(models.Model):
    """Immutable web utterance, scoped to the conversation before its target is known."""
    id = models.BigAutoField(primary_key=True)
    tenant = fk(Organization)
    conversation = fk(Conversation)
    event_id = models.UUIDField()
    body = models.CharField(max_length=8000)
    scope = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "conversation", "event_id"], name="axon_reading_event"),
        ]
        indexes = [models.Index(fields=["tenant", "conversation", "-id"], name="axon_reading_latest")]


class Aftercare(TenantRecord):
    """Append-only changes to the disposition of a submitted CRM request."""
    case = fk(Case)
    offer = fk(Offer)
    replacement = fk(Case, null=True)
    event_id = models.UUIDField()
    revision = models.PositiveBigIntegerField()
    state = models.CharField(max_length=16)
    actor = fk(Membership, null=True)
    reason = models.CharField(max_length=500, blank=True)
    evidence = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "case", "revision"], name="axon_aftercare_revision"),
            models.UniqueConstraint(fields=["tenant", "case", "event_id"], name="axon_aftercare_event"),
            models.UniqueConstraint(fields=["tenant", "replacement"], condition=Q(state="draft"),
                                    name="axon_aftercare_origin"),
            models.CheckConstraint(condition=Q(revision__gt=0) & (
                (Q(state__in=["approved", "rejected"], actor__isnull=False) & ~Q(reason="")) |
                Q(state__in=["draft", "pending", "withdrawn"], actor__isnull=True, reason="")
            ), name="axon_aftercare_valid"),
        ]


class Operation(TenantRecord):
    case = fk(Case)
    offer = fk(Offer)
    action_key = models.CharField(max_length=256)
    kind = models.CharField(max_length=32)
    state = models.CharField(max_length=16, default="pending")
    receipt = models.CharField(max_length=512, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=["request", "reserve", "manual_confirm"])
                & Q(state__in=["pending", "succeeded", "failed", "unknown"]) & ~Q(action_key="")
                & (~Q(state="succeeded") | Q(receipt__regex=r"\S")),
                name="axon_valid_action",
            ),
            models.UniqueConstraint(fields=["tenant", "action_key"], name="axon_action_key"),
            models.UniqueConstraint(
                fields=["tenant", "receipt"],
                condition=Q(kind__in=["reserve", "manual_confirm"], state="succeeded"),
                name="axon_confirmation_receipt_once",
            ),
            models.UniqueConstraint(fields=["tenant", "offer", "kind"], name="axon_offer_once"),
            models.UniqueConstraint(
                fields=["tenant", "case"], condition=Q(kind="request", state="succeeded"),
                name="axon_case_submission",
            ),
            models.UniqueConstraint(
                fields=["tenant", "case"],
                condition=Q(kind__in=["reserve", "manual_confirm"]) & ~Q(state="failed"),
                name="axon_one_confirmation",
            ),
        ]


class Audit(TenantRecord):
    actor = fk(Membership, null=True, blank=True)
    topic = models.CharField(max_length=128)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["tenant", "-created_at"], name="axon_audit_recent")]


class Outbox(TenantRecord):
    conversation = fk(Conversation)
    epoch = models.PositiveBigIntegerField(default=0)
    topic = models.CharField(max_length=128)
    event_key = models.CharField(max_length=256)
    payload = models.JSONField(default=dict)
    state = models.CharField(max_length=16, default="queued")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "event_key"], name="axon_outbox_idem"),
            models.CheckConstraint(
                condition=Q(state__in=["queued", "sent", "cancelled"]) & ~Q(event_key=""),
                name="axon_outbox_state",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "created_at", "id"], condition=Q(state="queued"),
                         name="axon_dispatch_ready")
        ]

# Discover the isolated hotel room inventory models during Django app loading.
from .inventory_models import InventoryHold, InventoryLedger, InventoryUnit  # noqa: E402,F401
