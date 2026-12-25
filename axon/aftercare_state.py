"""Read the original and replacement independently. Callers serialize on conversation."""
from .core.common import Conflict
from .models import Aftercare

ACTIVE = ("draft", "pending")


def last(case):
    return Aftercare.objects.filter(tenant_id=case.tenant_id, case=case).order_by("-revision").first()


def origin(case):
    # A replacement can belong to only one chain. Later requests on the
    # original may use another replacement and must not revive this one.
    return Aftercare.objects.filter(tenant_id=case.tenant_id, replacement=case).order_by("-revision").first()


def snapshot(entry, offer_id=None):
    if not entry:
        return dict(state="none", revision=0, offer_id=offer_id)
    return dict(state=entry.state, revision=entry.revision, offer_id=entry.offer_id,
                kind="change" if entry.replacement_id else "cancel",
                replacement_case_id=entry.replacement_id, case_id=entry.case_id)


def restrictions(case):
    """Return (open review, retired request). A retired request keeps its proof."""
    outgoing, incoming = last(case), origin(case)
    active = any(e and e.state in ACTIVE for e in (outgoing, incoming))
    retired = bool((outgoing and outgoing.state == "approved")
                   or (incoming and incoming.state in ("withdrawn", "rejected")))
    return active, retired


def available(case):
    active, retired = restrictions(case)
    if active or retired:
        raise Conflict("request_under_review" if active else "request_retired")


def frozen_draft(case):
    entry = origin(case)
    return bool(entry and entry.state in ("withdrawn", "rejected"))


def with_lifecycle(rows):
    """Read one tenant-scoped snapshot per case. Keep original case numbers stable."""
    from django.db.models import Exists, OuterRef, Subquery
    from .models import DealTransition, Operation
    scope = dict(tenant_id=OuterRef("tenant_id"), case_id=OuterRef("pk"))
    outgoing = Aftercare.objects.filter(**scope).order_by("-revision")
    incoming = Aftercare.objects.filter(tenant_id=OuterRef("tenant_id"),
                                       replacement_id=OuterRef("pk")).order_by("-revision")
    deals = DealTransition.objects.filter(**scope).order_by("-revision")
    return rows.annotate(
        latest_change=Subquery(outgoing.values("state")[:1]),
        successor=Subquery(outgoing.values("replacement_id")[:1]),
        previous_change=Subquery(incoming.values("state")[:1]),
        last_outcome=Subquery(deals.values("target_kind")[:1]),
        reconciling=Exists(Operation.objects.filter(**scope, state__in=("pending", "unknown"))))


def disposition(case):
    """A receipt remains evidence even when it no longer describes a current request."""
    if case.latest_change == "approved":
        return "replaced" if case.successor else "cancelled"
    if case.previous_change in ("rejected", "withdrawn"):
        return case.previous_change
    if case.reconciling:
        return "reconciling"
    if case.last_outcome in ("lost", "completed"):
        return "closed"
    if case.latest_change == "pending":
        return "change_pending" if case.successor else "cancel_pending"
    if case.previous_change == "pending":
        return "replacement_pending"
    return "current"
