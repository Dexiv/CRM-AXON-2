"""Isolated room-night ledger; these rows are not supplier/PMS reservations."""
from django.db import models
from django.db.models import F, Q

from .models import Membership, Organization, TenantRecord, fk, scoped


class InventoryLedger(TenantRecord):
    # A row explicitly states the dates for which the local room list is complete.
    start = models.DateField()
    end = models.DateField()
    source = models.CharField(max_length=16, default="local_demo")

    class Meta:
        constraints = scoped(
            models.UniqueConstraint(fields=["tenant"], name="inv_one_ledger"),
            models.CheckConstraint(condition=Q(start__lt=F("end")), name="inv_ledger_dates"),
            models.CheckConstraint(condition=Q(source="local_demo"), name="inv_ledger_source"),
        )


class InventoryUnit(models.Model):
    # A numeric unit key allows our GiST overlap constraint to use built-in PG types only.
    id = models.BigAutoField(primary_key=True)
    tenant = fk(Organization)
    code = models.CharField(max_length=32)
    category = models.CharField(max_length=24)
    capacity = models.PositiveSmallIntegerField()
    in_service = models.BooleanField(default=True)

    class Meta:
        constraints = scoped(
            models.UniqueConstraint(fields=["tenant", "code"], name="inv_unit_code"),
            models.CheckConstraint(condition=Q(capacity__gte=1, capacity__lte=8), name="inv_unit_capacity"),
            models.CheckConstraint(condition=Q(category__in=["standard_twin", "standard_double", "comfort", "family"]),
                                   name="inv_unit_category"),
        )


class InventoryHold(TenantRecord):
    unit = fk(InventoryUnit)
    actor = fk(Membership, null=True)  # null only on seeded examples, no guest details stored
    request_id = models.UUIDField()
    arrival = models.DateField()
    departure = models.DateField()
    guests = models.PositiveSmallIntegerField()
    state = models.CharField(max_length=12)
    expires_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Replacement is a new immutable generation, never a rewrite of the original request.
    replaces = fk("InventoryHold", null=True)
    replaces_state = models.CharField(max_length=12, null=True)

    class Meta:
        constraints = scoped(
            models.UniqueConstraint(fields=["tenant", "request_id"], name="inv_request_once"),
            models.UniqueConstraint(fields=["tenant", "replaces"], condition=Q(replaces__isnull=False),
                                    name="inv_replacement_once"),
            models.CheckConstraint(condition=Q(replaces__isnull=True,replaces_state__isnull=True) |
                                   Q(replaces__isnull=False,replaces_state__in=["held","confirmed"],
                                     replaces_state__isnull=False), name="inv_replacement_pair"),
            models.CheckConstraint(condition=~Q(replaces=F("id")),name="inv_replacement_not_self"),
            models.CheckConstraint(condition=Q(arrival__lt=F("departure")), name="inv_hold_dates"),
            models.CheckConstraint(condition=Q(guests__gte=1, guests__lte=8), name="inv_hold_guests"),
            models.CheckConstraint(condition=Q(state__in=["held", "confirmed", "cancelled", "expired"]),
                                   name="inv_hold_state"),
            models.CheckConstraint(condition=~Q(state="held") | Q(expires_at__isnull=False), name="inv_hold_expiry"),
        )
        indexes = [models.Index(fields=["tenant", "state", "expires_at"], name="inv_expiring_holds")]
