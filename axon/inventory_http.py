"""Staff-only, CSRF-protected routes to the local hotel inventory."""
from django.core.exceptions import PermissionDenied

from . import inventory, views


@views.endpoint("GET")
def availability(request, data, tenant):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    q = request.GET
    if not {"arrival", "departure", "guests"} <= set(q) <= {"arrival","departure","guests","category","options","adults_only","nearby","rate_preference"}:
        raise ValueError("query")
    if any(len(q.getlist(key)) != 1 for key in q) or q["guests"] not in "12345678" or len(q["guests"]) != 1:
        raise ValueError("query")
    flags = ("options", "adults_only", "nearby")
    if any(q.get(name) not in (None, "0", "1") for name in flags):
        raise ValueError("options")
    options = q.get("options") == "1"
    pref=q.get("rate_preference","any")
    if pref not in ("any","standard") or not options and pref!="any":
        raise ValueError("rate_preference")
    if not options and any(q.get(k) == "1" for k in ("adults_only", "nearby")):
        raise ValueError("options")
    return inventory.staff_snapshot(tenant, actor, arrival=q["arrival"], departure=q["departure"],
                                    guests=int(q["guests"]), category=q.get("category"),
                                    options=options, adults_only=q.get("adults_only")=="1",
                                    nearby=q.get("nearby")=="1",rate_preference=pref)


@views.endpoint("POST")
def holds(request, data, tenant):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    return inventory.change(tenant, views.member(request, tenant, admin=True), data)


@views.endpoint("GET")
def calendar(request,data,tenant):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor=views.member(request,tenant)
    q=request.GET
    if not {"arrival","departure"}<=set(q)<={"arrival","departure","category"}:
        raise ValueError("query")
    if any(len(q.getlist(key))!=1 for key in q):
        raise ValueError("query")
    from .inventory_calendar import calendar as read
    return read(tenant,actor,arrival=q["arrival"],departure=q["departure"],category=q.get("category"))
