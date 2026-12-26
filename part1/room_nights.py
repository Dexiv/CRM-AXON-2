"""Staff read-only endpoint for room-night planning (not financial/occupancy data)."""
from django.core.exceptions import PermissionDenied
from axon import views
from room_night_metrics import aggregate, period


@views.endpoint("GET")
def summary(request, data, tenant):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor = views.member(request, tenant)
    query = request.GET
    if set(query) != {"arrival", "departure"} or any(len(query.getlist(k)) != 1 for k in query):
        raise ValueError("query")
    arrival, departure = query["arrival"], query["departure"]
    period(arrival, departure)
    # Import on demand: the inventory is solely responsible for its snapshot,
    # permissions, ledger horizon and concurrent-writer consistency.
    from axon.inventory_calendar import calendar
    evidence = calendar(tenant, actor, arrival=arrival, departure=departure, include_details=False)
    return aggregate(evidence, arrival=arrival, departure=departure)
