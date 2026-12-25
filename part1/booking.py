"""Booking state of a case for its card: AXON 0.77 keeps the request (the guest's submission) and the booking
(a supplier reserve or a staff manual_confirm with an external reference) as separate operations.

The decision itself stays in the core (axon.confirmations: the administrator only). This module only reads, for
those who may open the card (admin or assignee): whether the booking is confirmed, by whom, under which number,
and which reserve has no result yet. The administrator's reason is shown to the administrator only.
"""
from datetime import timedelta

BOOKING_KINDS = ("reserve", "manual_confirm")
STALL = timedelta(minutes=15)  # axon.confirmations.STALL: a pending reserve may then be marked unknown


def _reference(receipt: str) -> tuple[str | None, str | None]:
    system, sep, value = receipt.partition(":")
    return (system, value) if sep else (None, receipt or None)


def booking_state(ops: list, decisions: list, *, now, admin: bool) -> dict:
    """ops: the case's operations; decisions: audit records of confirmation commands (operation, by, reason)."""
    booking = [o for o in ops if o["kind"] in BOOKING_KINDS]
    current = next((o for o in booking if o["state"] != "failed"), None)
    open_ops = [{"id": o["id"], "kind": o["kind"], "state": o["state"], "created_at": o["created_at"],
                 "stalled": o["state"] == "unknown" or now - o["created_at"] >= STALL}
                for o in booking if o["state"] in ("pending", "unknown")]
    state = {"status": "none", "source": None, "reference": None, "system": None, "by": None, "at": None,
             "reason": None, "open": open_ops}
    if current is None:
        return {**state, "status": "failed" if booking else "none"}
    if current["state"] != "succeeded":
        return {**state, "status": "unresolved"}
    system, reference = _reference(current["receipt"])
    made = next((d for d in reversed(decisions) if d["operation"] == current["id"]), None)
    return {**state, "status": "confirmed", "source": "staff" if current["kind"] == "manual_confirm" else "supplier",
            "reference": reference, "system": system, "by": made["by"] if made else None,
            "at": made["created_at"] if made else current["created_at"],
            "reason": made["reason"] if made and admin else None}


def case_booking(request, tenant, case_id) -> dict:
    """GET part1/cases/<id>/booking: the card's booking line. Admin or assignee; a guest token is refused."""
    from django.core.exceptions import PermissionDenied
    from django.utils import timezone
    from axon import views
    from axon.models import Audit, Operation
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    case = views.accessible(tenant, actor).get(pk=case_id)
    ops = list(Operation.objects.filter(tenant=tenant, case=case).order_by("created_at", "pk").values(
        "id", "kind", "state", "receipt", "created_at"))
    for o in ops:
        o["id"] = str(o["id"])
    records = (Audit.objects.filter(tenant=tenant, topic__startswith="confirmation.", payload__case=str(case.pk))
               .select_related("actor__user").order_by("created_at", "id"))
    decisions = [{"operation": a.payload.get("operation"), "by": a.actor.user.username if a.actor_id else None,
                  "reason": a.payload.get("reason"), "created_at": a.created_at} for a in records]
    return {"case_id": case.pk, **booking_state(ops, decisions, now=timezone.now(), admin=actor.role == "admin")}
