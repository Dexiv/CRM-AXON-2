"""Local, tenant-bound room-night inventory. Never a PMS or supplier confirmation.

Queries check continuity of ONE physical unit for the entire [arrival, departure)
interval, not the minimum of unrelated daily counts. There is no price calculation.
Writers serialize per hotel, re-read inventory and time after locking, and rely on a
database exclusion constraint as the final protection against overlapping allocations.
"""
from datetime import date, timedelta
import os
from uuid import NAMESPACE_URL, UUID, uuid5

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Count, Exists, Max, OuterRef, Q
from django.utils import timezone

from .models import Audit, InventoryHold, InventoryLedger, InventoryUnit, Membership
from .studio import Conflict


CATEGORIES = {
    "standard_twin": "Standard Twin", "standard_double": "Standard Double",
    "comfort": "Comfort", "family": "Family",
}
HOLD_TTL = timedelta(minutes=15)
MAX_NIGHTS, HORIZON = 30, 180


def _fixture(tenant):
    return bool(settings.LOCAL and settings.AXON_FIXTURES and not os.getenv("LAB_EXPERIMENT")
                and tenant.slug == "nomad-lab" and tenant.enabled)


def _date(value):
    if type(value) is date:
        return value
    if type(value) is not str or len(value) != 10:
        raise ValueError("date_iso")
    result = date.fromisoformat(value)
    if value != result.isoformat():
        raise ValueError("date_iso")
    return result


def _uuid(value):
    if type(value) is not str or len(value) != 36:
        raise ValueError("uuid")
    parsed = UUID(value)
    if str(parsed) != value.lower():
        raise ValueError("uuid")
    return parsed


def _inputs(arrival, departure, guests, category=None):
    start, end = _date(arrival), _date(departure)
    if not 1 <= (end - start).days <= MAX_NIGHTS or type(guests) is not int or not 1 <= guests <= 8:
        raise ValueError("stay")
    if category is not None and (type(category) is not str or category not in CATEGORIES):
        raise ValueError("category")
    return start, end


def _ledger(tenant):
    return InventoryLedger.objects.filter(tenant=tenant, source="local_demo").first() if _fixture(tenant) else None


def _in_horizon(ledger, start, end, now):
    return max(ledger.start, timezone.localdate(now)) <= start < end <= ledger.end


def _used(tenant, start, end, now, *, except_id=None):
    rows=(InventoryHold.objects.filter(tenant=tenant, unit_id=OuterRef("pk"),
                                         arrival__lt=end, departure__gt=start)
          .filter(Q(state="confirmed") | Q(state="held", expires_at__gt=now)))
    return rows.exclude(pk=except_id) if except_id is not None else rows


def lookup(tenant, *, arrival, departure, guests, category=None):
    """Guest-safe, read-only snapshot: never returns room identifiers, holds or guest data."""
    start, end = _inputs(arrival, departure, guests, category)
    now = timezone.now()
    ledger = _ledger(tenant)
    result = {
        "source": "local_demo" if ledger else "none", "status": "unknown",
        "checked_at": now.isoformat(), "arrival": start.isoformat(), "departure": end.isoformat(),
        "guests": guests, "categories": [],
        "horizon": {"start": ledger.start.isoformat(), "end": ledger.end.isoformat()} if ledger else None,
    }
    if not ledger:
        if not settings.LOCAL:
            # A separately provisioned read-only export; no PMS action is performed here.
            from .pms_snapshot import lookup_if_configured
            snapshot = lookup_if_configured(tenant, start, end, guests, category, now)
            if snapshot is not None:
                return snapshot
        return {**result, "reason": "no_source"}
    if not _in_horizon(ledger, start, end, now):
        return {**result, "reason": "outside_horizon"}
    units = InventoryUnit.objects.filter(tenant=tenant)
    if category:
        units = units.filter(category=category)
    fits = Q(in_service=True, capacity__gte=guests) & ~Exists(_used(tenant, start, end, now))
    rows = {r["category"]: r for r in units.values("category").annotate(
        maximum=Max("capacity"), remaining=Count("id", filter=fits))}
    expected = [category] if category else CATEGORIES
    # No catalog entry must not masquerade as proof that all rooms are occupied.
    if any(code not in rows for code in expected):
        return {**result, "reason": "no_source"}
    result["categories"] = [
        {"code": code, "label": CATEGORIES[code], "capacity": rows[code]["maximum"],
         "available_units": rows[code]["remaining"]} for code in expected
    ]
    available = any(row["available_units"] for row in result["categories"])
    reason = "checked" if available else ("capacity" if all(
        r["capacity"] < guests for r in result["categories"]) else "no_units")
    return {**result, "status": "available" if available else "unavailable", "reason": reason}


def _lock(tenant):
    # This namespace belongs to the room ledger only. A 64-bit hash collision would
    # serialize two otherwise independent hotels; it cannot expose any data.
    # Bound latency rather than leaving a web worker waiting behind a stuck transaction.
    # Keep a shorter site-wide timeout when one exists, and restore the session's
    # original value even if this function runs inside an existing transaction.
    try:
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute("SELECT current_setting('lock_timeout'), setting::bigint "
                        "FROM pg_settings WHERE name='lock_timeout'")
            original, milliseconds = cur.fetchone()
            capped = milliseconds == 0 or milliseconds > 2500
            if capped:
                cur.execute("SELECT set_config('lock_timeout','2500ms',true)")
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                        [f"axon:room-ledger:{tenant.pk}"])
            if capped:
                cur.execute("SELECT set_config('lock_timeout',%s,true)", [original])
    except OperationalError as error:
        if getattr(error.__cause__, "sqlstate", None) == "55P03":
            raise Conflict("inventory_busy") from None
        raise


def _effective(h, now):
    return "expired" if h.state == "held" and h.expires_at <= now else h.state


def _version(hold_id,state):
    return f"{hold_id}:{state}"


def _serialize(h, now):
    state = _effective(h,now)
    child=InventoryHold.objects.filter(tenant_id=h.tenant_id,replaces_id=h.pk).values_list("pk",flat=True).first()
    return {"id": str(h.pk), "unit": h.unit.code, "category": h.unit.category,
            "arrival": h.arrival.isoformat(), "departure": h.departure.isoformat(), "guests": h.guests,
            "state": state, "expires_at": h.expires_at.isoformat() if state == "held" else None,
            "created_at": h.created_at.isoformat(), "version":_version(h.pk,state),
            "replaces_id":str(h.replaces_id) if h.replaces_id else None,
            "replaced_by_id":str(child) if child else None}


def _log(tenant, actor, hold, action, *, before=None, after=None):
    # No guest names, contacts or notes are copied into the audit.
    payload={"hold":str(hold.pk),"unit":hold.unit.code,"state":hold.state}
    if before is not None:
        payload["before"]=before
    if after is not None:
        payload["after"]=after
    Audit.objects.create(tenant=tenant, actor=actor, topic=f"inventory.{action}",payload=payload)


def _reply(h, now, duplicate):
    return {"source": "local_demo", "duplicate": duplicate, "hold": _serialize(h, now)}


def _candidate(tenant, category, guests, start, end, now, *, previous=None):
    catalog = InventoryUnit.objects.filter(tenant=tenant, category=category)
    if not catalog.exists():
        raise Conflict("inventory_unknown")
    available=(catalog.filter(in_service=True, capacity__gte=guests)
                .filter(~Exists(_used(tenant,start,end,now,except_id=previous.pk if previous else None))))
    unit=available.filter(pk=previous.unit_id).first() if previous else None
    unit=unit or available.order_by("code").first()
    if unit is None:
        raise Conflict("inventory_unavailable")
    return unit


def _create_hold(tenant,actor,unit,request_id,start,end,guests,state,expires_at,previous=None):
    try:
        with transaction.atomic():
            return InventoryHold.objects.create(tenant=tenant,unit=unit,actor=actor,request_id=request_id,
                           arrival=start,departure=end,guests=guests,state=state,expires_at=expires_at,
                           replaces=previous,replaces_state=state if previous else None)
    except IntegrityError as error:
        constraint=getattr(getattr(error.__cause__,"diag",None),"constraint_name",None)
        if constraint=="inv_no_double_booking":
            raise Conflict("inventory_unavailable") from None
        if constraint=="inv_request_once":
            raise Conflict("inventory_idempotency_conflict") from None
        if constraint=="inv_replacement_once":
            raise Conflict("inventory_hold_changed") from None
        raise


def staff_snapshot(tenant, actor, *, arrival, departure, guests, category=None,
                   options=False, adults_only=False, nearby=False, rate_preference="any"):
    if actor.tenant_id != tenant.pk or not actor.enabled:
        raise PermissionDenied
    inputs = dict(arrival=arrival, departure=departure, guests=guests, category=category)
    if options:
        from .stay_options import evaluate
        result = evaluate(tenant, **inputs, adults_only=adults_only, nearby=nearby,rate_preference=rate_preference)
    else:
        result = lookup(tenant, **inputs)
    manage = actor.role == "admin" and result["source"] == "local_demo"
    holds = []
    truncated = False
    if manage and result["status"] != "unknown":
        now = timezone.now()
        reservations = InventoryHold.objects.filter(
            tenant=tenant, arrival__lt=result["departure"], departure__gt=result["arrival"]
        ).filter(Q(state="confirmed") | Q(state="held", expires_at__gt=now))
        if category:
            reservations = reservations.filter(unit__category=category)
        rows = list(reservations.select_related("unit").order_by("arrival", "unit__code", "pk")[:101])
        holds = [_serialize(h, now) for h in rows[:100]]
        truncated = len(rows) > 100
    return {**result, "holds": holds, "holds_truncated": truncated, "can_manage": manage}


@transaction.atomic
def change(tenant, actor, data):
    """Staff-only local allocation; every reschedule is an atomic new generation."""
    if not Membership.objects.filter(tenant=tenant, pk=actor.pk, enabled=True, role="admin").exists():
        raise PermissionDenied
    if not _fixture(tenant):
        raise Conflict("inventory_unknown")
    if type(data) is not dict:
        raise ValueError("body")
    action=data.get("action")
    hold_id,expected=None,None
    if action in ("hold","reschedule"):
        keys={"action","arrival","departure","guests","category","request_id"}
        if action=="reschedule":
            keys|={"hold_id","expected_state","expected_version"}
        if set(data)!=keys:
            raise ValueError("body")
        category,guests=data["category"],data["guests"]
        if category is None:
            raise ValueError("category")
        start,end=_inputs(data["arrival"],data["departure"],guests,category)
        request_id=_uuid(data["request_id"])
        if action=="reschedule":
            hold_id=_uuid(data["hold_id"])
            expected=data["expected_state"]
            if expected not in ("held","confirmed") or data["expected_version"]!=_version(hold_id,expected):
                raise ValueError("expected_version")
    elif action in ("cancel","confirm"):
        if set(data)!={"action","hold_id"}:
            raise ValueError("body")
        hold_id=_uuid(data["hold_id"])
    else:
        raise ValueError("action")
    _lock(tenant)
    now=timezone.now()
    ledger=_ledger(tenant)
    if not ledger:
        raise Conflict("inventory_unknown")
    holds=InventoryHold.objects.filter(tenant=tenant).select_related("unit")
    if action in ("hold","reschedule"):
        prior=holds.filter(request_id=request_id).first()
        if prior:
            signature=(prior.actor_id,prior.arrival,prior.departure,prior.guests,prior.unit.category,
                       prior.replaces_id,prior.replaces_state)
            if signature!=(actor.pk,start,end,guests,category,hold_id,expected):
                raise Conflict("inventory_idempotency_conflict")
            # Preserve original returned generation and explicit link, even if cancelled or replaced again.
            return _reply(prior,now,True)
        if not _in_horizon(ledger,start,end,now):
            raise Conflict("inventory_unknown")
        previous=None
        if action=="reschedule":
            previous=holds.get(pk=hold_id)
            actual=_effective(previous,now)
            if actual=="expired":
                raise Conflict("inventory_hold_expired")
            if actual=="cancelled":
                raise Conflict("inventory_hold_closed")
            if actual!=expected:
                raise Conflict("inventory_hold_changed")
            if not _in_horizon(ledger,previous.arrival,previous.departure,now):
                raise Conflict("inventory_hold_closed")
            if (previous.arrival,previous.departure,previous.guests,previous.unit.category)==(start,end,guests,category):
                raise Conflict("inventory_no_change")
        # Expired holds no longer occupy rooms, but must release the DB exclusion on mutation.
        InventoryHold.objects.filter(tenant=tenant,state="held",expires_at__lte=now).update(state="expired")
        unit=_candidate(tenant,category,guests,start,end,now,previous=previous)
        if previous is None:
            h=_create_hold(tenant,actor,unit,request_id,start,end,guests,"held",now+HOLD_TTL)
            _log(tenant,actor,h,"hold",after=_serialize(h,now))
        else:
            before=_serialize(previous,now)
            state=previous.state
            # The original is released only in the same transaction as the new generation;
            # exclusion or any other failure rolls back the entire replacement.
            previous.state="cancelled"
            previous.save(update_fields=["state"])
            h=_create_hold(tenant,actor,unit,request_id,start,end,guests,state,previous.expires_at,previous=previous)
            _log(tenant,actor,h,"reschedule",before=before,after=_serialize(h,now))
        return _reply(h,now,False)
    h=holds.get(pk=hold_id)
    target="confirmed" if action=="confirm" else "cancelled"
    if h.state==target:
        return _reply(h,now,True)
    if _effective(h,now)=="expired":
        raise Conflict("inventory_hold_expired")
    if h.state=="cancelled" or not _in_horizon(ledger,h.arrival,h.departure,now):
        raise Conflict("inventory_hold_closed")
    if action=="confirm" and not h.unit.in_service:
        raise Conflict("inventory_unavailable")
    before=_serialize(h,now)
    h.state=target
    h.save(update_fields=["state"])
    _log(tenant,actor,h,action,before=before,after=_serialize(h,now))
    return _reply(h,now,False)


@transaction.atomic
def seed_local_inventory(tenant, *, today=None):
    """Seed once on a disposable Nomad fixture. Deliberately not a production data migration."""
    if not _fixture(tenant):
        return False
    _lock(tenant)
    baseline = today if today is not None else timezone.localdate()
    _, created = InventoryLedger.objects.get_or_create(
        tenant=tenant, defaults={"start":baseline, "end":baseline+timedelta(days=HORIZON)})
    if not created:
        return False
    rooms = {
        code: InventoryUnit.objects.create(tenant=tenant, code=code, category=category,
                                           capacity=capacity, in_service=in_service)
        for code, category, capacity, in_service in (
            ("T101", "standard_twin", 2, True), ("T102", "standard_twin", 2, True),
            ("D201", "standard_double", 2, True), ("D202", "standard_double", 2, False),
            ("C301", "comfort", 3, True), ("F401", "family", 4, True),
        )
    }
    for code, first, last in [("T101", 1, 3), ("T102", 3, 5), ("C301", 7, 10), ("F401", 14, 16)]:
        InventoryHold.objects.create(tenant=tenant, unit=rooms[code], guests=2, state="confirmed",
                                    request_id=uuid5(NAMESPACE_URL, f"axon:demo:{tenant.pk}:{code}"),
                                    arrival=baseline+timedelta(days=first), departure=baseline+timedelta(days=last))
    return True
