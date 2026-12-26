"""Read-only, bounded local plan calendar. Not evidence of past occupancy or a real PMS."""
from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import connection
from django.db.models import Q
from django.utils import timezone

from . import inventory
from .models import Audit, Membership


MAX_DAYS, MAX_UNITS, MAX_ROWS, MAX_HISTORY, MAX_EVENTS = 30, 200, 10000, 100, 200


def _history_row(row, now):
    hold_id, first, last, guests, state, expiry, created, replaces, child = row[7:]
    if state=="held" and (expiry is None or expiry<=now):
        state="expired"
    return {"id":str(hold_id),"unit":row[3],"category":row[4],"arrival":first.isoformat(),
            "departure":last.isoformat(),"guests":guests,"state":state,
            "expires_at":expiry.isoformat() if expiry and state=="held" else None,
            "created_at":created.isoformat(),"version":inventory._version(hold_id,state),
            "replaces_id":str(replaces) if replaces else None,"replaced_by_id":str(child) if child else None}


def _events(tenant, ids, now):
    if not ids:
        return [],False
    records=list(Audit.objects.filter(tenant=tenant,topic__in=["inventory.hold","inventory.confirm","inventory.cancel","inventory.reschedule"],
                    created_at__lte=now).filter(Q(payload__hold__in=ids)|Q(payload__before__id__in=ids))
                .order_by("-created_at","-pk").values("topic","payload","created_at")[:MAX_EVENTS+1])
    allowed=("id","unit","category","arrival","departure","guests","state","version","replaces_id","replaced_by_id")
    result=[]
    for r in records[:MAX_EVENTS]:
        p=r["payload"]
        event={"action":r["topic"].removeprefix("inventory."),"hold_id":p.get("hold"),
               "state":p.get("state"),"created_at":r["created_at"].isoformat()}
        for key in ("before","after"):
            if isinstance(p.get(key),dict):
                event[key]={k:p[key][k] for k in allowed if k in p[key]}
        result.append(event)
    return result,len(records)>MAX_EVENTS


def calendar(tenant, actor, *, arrival, departure, category=None, include_details=True):
    """One SQL snapshot of ledger, units and overlapping holds; employee aggregates only.

    Earlier calendar dates inside the source horizon describe the *currently
    recorded plan*, not historical check-in observations.
    """
    member=Membership.objects.filter(tenant=tenant,pk=actor.pk,enabled=True).first()
    if not member or not tenant.enabled:
        raise PermissionDenied
    admin=member.role=="admin" and include_details is True
    start,end=inventory._inputs(arrival,departure,1,category)
    now=timezone.now()
    base={"source":"none","status":"unknown","reason":"no_source","checked_at":now.isoformat(),
          "arrival":start.isoformat(),"departure":end.isoformat(),"horizon":None,"can_manage":False,
          "days":[],"units":[],"history":[],"history_truncated":False,"events":[],"events_truncated":False}
    if not inventory._fixture(tenant):
        # Existing supplier availability endpoint remains read-only; this source
        # cannot claim a complete per-room calendar or hotel plan history.
        return base
    with connection.cursor() as cur:
        cur.execute("""
 SELECT l.start,l.end,u.id,u.code,u.category,u.capacity,u.in_service,
        h.id,h.arrival,h.departure,h.guests,h.state,h.expires_at,h.created_at,h.replaces_id,x.id
 FROM axon_inventoryledger l
 LEFT JOIN axon_inventoryunit u ON u.tenant_id=l.tenant_id AND (%s::varchar IS NULL OR u.category=%s)
 LEFT JOIN axon_inventoryhold h ON h.tenant_id=l.tenant_id AND h.unit_id=u.id
                                   AND h.arrival<%s AND h.departure>%s
 LEFT JOIN axon_inventoryhold x ON x.tenant_id=l.tenant_id AND x.replaces_id=h.id
 WHERE l.tenant_id=%s AND l.source='local_demo'
 ORDER BY u.code,h.arrival,h.id LIMIT %s
 """,[category,category,end,start,tenant.pk,MAX_ROWS+1])
        rows=cur.fetchall()
    if not rows:
        return base
    first,last=rows[0][:2]
    base.update(source="local_demo",horizon={"start":first.isoformat(),"end":last.isoformat()})
    if not first<=start<end<=last:
        return {**base,"reason":"outside_horizon"}
    if len(rows)>MAX_ROWS:
        return {**base,"reason":"source_limit"}
    units={}
    history=[]
    for row in rows:
        uid=row[2]
        if uid is None:
            continue
        unit=units.setdefault(uid,{"code":row[3],"category":row[4],"capacity":row[5],
                                   "in_service":row[6],"holds":[],"nights":[]})
        if row[7] is not None:
            record=_history_row(row,now)
            unit["holds"].append(record)
            history.append(record)
    if len(units)>MAX_UNITS:
        return {**base,"reason":"source_limit"}
    categories=[category] if category else list(inventory.CATEGORIES)
    if any(not any(u["category"]==c for u in units.values()) for c in categories):
        return {**base,"reason":"no_source"}

    days=[]
    for offset in range((end-start).days):
        day=(start+timedelta(days=offset)).isoformat()
        daily=[]
        for code in categories:
            candidates=[u for u in units.values() if u["category"]==code]
            data={"code":code,"label":inventory.CATEGORIES[code],"capacity":max(u["capacity"] for u in candidates),
                  "total_units":len(candidates),"in_service_units":0,"out_of_service_units":0,
                  "free_units":0,"held_units":0,"confirmed_units":0,"cancelled_holds":0,"expired_holds":0,
                  "out_of_service_active_holds":0}
            for u in candidates:
                intersect=[h for h in u["holds"] if h["arrival"]<=day<h["departure"]]
                active=[h for h in intersect if h["state"] in ("held","confirmed")]
                if len(active)>1:
                    # A corrupted source must never imply false vacancy.
                    return {**base,"reason":"source_invalid"}
                data["cancelled_holds"]+=sum(h["state"]=="cancelled" for h in intersect)
                data["expired_holds"]+=sum(h["state"]=="expired" for h in intersect)
                if u["in_service"]:
                    data["in_service_units"]+=1
                    state=active[0]["state"] if active else "free"
                    data[state+"_units"]+=1
                else:
                    data["out_of_service_units"]+=1
                    data["out_of_service_active_holds"]+=len(active)
                    state="out_of_service"
                if admin:
                    cell={"date":day,"state":state}
                    if active and u["in_service"]:
                        cell["hold_id"]=active[0]["id"]
                    u["nights"].append(cell)
            daily.append(data)
        days.append({"date":day,"categories":daily})
    result={**base,"status":"known","reason":"checked","days":days,"can_manage":admin}
    if not admin:
        return result
    rows=sorted(history,key=lambda r:(r["created_at"],r["id"]),reverse=True)
    visible=rows[:MAX_HISTORY]
    events,truncated=_events(tenant,[r["id"] for r in visible],now)
    result.update(units=[{k:v for k,v in u.items() if k!="holds"} for u in units.values()],
                  history=visible,history_truncated=len(rows)>MAX_HISTORY,
                  events=events,events_truncated=truncated,events_checked_at=now.isoformat())
    return result
