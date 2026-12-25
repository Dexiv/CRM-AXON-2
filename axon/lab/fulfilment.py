"""Isolated provider fault harness. No network driver and no route from chat or HTTP."""
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction

from architecture.profiles.validator import keys
from ..channels.http import scope
from ..confirmations import LockedCase, REFERENCE, reference, save_result
from ..core.common import Conflict, digest
from ..extensions.sales_flow import check_current
from ..models import Operation
from ..workflow import canonical_id


@dataclass(frozen=True)
class Ticket:
    key: str
    tenant: str
    case: str
    offer: str
    operation: str
    terms: str


@dataclass(frozen=True)
class Result:
    ticket: Ticket
    state: str
    reference: str


def _ticket(op, offer):
    return Ticket(op.action_key, str(op.tenant_id), str(op.case_id), str(op.offer_id), str(op.pk),
                  digest([offer.evidence, str(offer.total), offer.currency]))


def _prepare(locked, data):
    keys(data, {"offer_id","event_id","expected_case_revision","expected_deal_revision"}, "simulation")
    topic = "simulation.authorized"
    key, signature, prior = locked.command(data, topic)
    offer = locked.accepted(canonical_id(data["offer_id"]))
    if offer.evidence.get("source") != "fixture":
        raise PermissionDenied
    if prior:
        op = next((op for op in locked.confirmations if str(op.pk) == prior), None)
        if not op or op.kind != "reserve" or op.offer_id != offer.pk or op.action_key != key:
            raise Conflict("operation_mismatch")
    else:
        locked.start_allowed()
        check_current(locked, offer)
        op = Operation.objects.create(tenant=locked.tenant, case=locked.case, offer=offer,
                                      action_key=key, kind="reserve", state="pending")
        locked.record(op, topic, key, signature)
    return _ticket(op, offer), op.state, bool(prior)


def _finish(locked, ticket, result, lookup):
    offer = locked.accepted(ticket.offer)
    op = next((op for op in locked.confirmations if str(op.pk) == ticket.operation), None)
    if not op or op.kind != "reserve" or _ticket(op, offer) != ticket:
        raise Conflict("operation_mismatch")
    final = (type(result) is Result and result.ticket == ticket
             and result.state in ("succeeded","failed") and type(result.reference) is str
             and REFERENCE.fullmatch(result.reference))
    state = result.state if final else "unknown"
    receipt = reference("fixture", result.reference) if final else ""
    if op.state in ("succeeded","failed"):
        if final and (op.state != state or op.receipt != receipt):
            raise Conflict("inconsistent_provider_result")
        return op.state
    if not final and (lookup or op.state == "unknown"):
        # A second worker may be polling while the first call is still in flight.
        # Neither a timeout nor a negative search proves the original write failed.
        return op.state
    reason = None
    try:
        save_result(op, state, receipt)
    except Conflict as error:
        if str(error) != "receipt_already_bound":
            raise
        # A reused confirmation cannot prove either success or failure here.
        op.refresh_from_db()
        if op.state == "unknown":
            return op.state
        reason = str(error)
        state, receipt = "unknown", ""
        save_result(op, state, receipt)
    topic = "simulation.reconciled" if lookup else "simulation.returned"
    key = f"simulation/{op.pk}/{state}"
    locked.record(op, topic, key, digest([ticket.key, state, receipt]), reason=reason)
    return state


def simulate(slug, case_id, actor_id, data, adapter):
    """Explicit administrator exercise only. A repeated command can only read status."""
    if not (settings.LOCAL and settings.AXON_FIXTURES and actor_id):
        raise PermissionDenied
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError("requires_independent_commit")
    with transaction.atomic(durable=True):
        locked = LockedCase(scope(slug), case_id, actor_id)
        ticket, state, lookup = _prepare(locked, data)
    if state in ("succeeded","failed"):
        return state
    try:
        result = adapter.status(ticket) if lookup else adapter.submit(ticket)
    except Exception:
        # No exception message, provider response or credentials in audit.
        result = None
    with transaction.atomic(durable=True):
        tenant = scope(slug)
        if str(tenant.pk) != ticket.tenant:
            raise Conflict("operation_mismatch")
        return _finish(LockedCase(tenant, ticket.case), ticket, result, lookup)
