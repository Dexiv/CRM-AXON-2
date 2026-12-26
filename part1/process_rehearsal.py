"""Read-only hypothetical transition at an arbitrary stage; never modifies a case."""
from architecture.profiles.validator import keys,require
from axon.core import pipeline
from comparison import snapshot
from funnel import check_boundary


def review_guard(obj, scenarios, review):
    """New clients bind the exact active version and scenario set they reviewed.

    Publication still validates current scenarios inside profile lock. Legacy
    callers without review retain that existing validation contract, not the
    new UI's compare-and-swap binding.
    """
    from axon.core.common import Conflict
    if review is None:
        return
    keys(review,{"active","version"},"review")
    require(type(review["active"]) is int and type(review["version"]) is int
            and review["active"]>0 and review["version"]>=0,"review")
    if not obj.active_id or review["active"]!=obj.active.number:
        raise Conflict("stale_draft")
    if review["version"]!=scenarios["version"]:
        raise Conflict("stale_scenarios")


def rehearse(code, original, candidate, data, *, validate, service):
    """Validate the exact unsaved/saved draft first, then reuse the execution guards.

    'available' means the edge is conditionally available for THIS hypothetical
    snapshot. A reason is still needed when required; no case, consent, offer,
    command, audit or message is created. The example carries no private fields.
    """
    check_boundary(original,candidate)
    validate(code,candidate)
    keys(data,{"stage","role","facts","submitted","pending","unresolved","disputed","reason_supplied"},"rehearsal")
    require(type(data["reason_supplied"]) is bool,"reason_supplied")
    graph=candidate["pipeline"]
    stages={x["id"]:x for x in graph["stages"]}
    current=data["stage"]
    require(type(current) is str and current in stages,"pipeline.stage")
    public={k:v for k,v in data.items() if k not in ("stage","reason_supplied")}
    state=snapshot(public,candidate["profile"],service(candidate).valid)
    available=pipeline.options(graph,current,data["role"],**state)
    ready={o["to"] for o in available["available"]}
    rejected={o["to"]:o["blocked_by"] for o in available["unavailable"]}
    transitions=[]
    for edge in graph["transitions"]:
        if edge["from"]!=current:
            continue
        target=stages[edge["to"]]
        if data["role"] not in edge["roles"]:
            blocked="role_excluded"
        elif target["id"] not in ready:
            blocked=rejected[target["id"]]
        elif edge["reason_required"] and not data["reason_supplied"]:
            blocked="reason_required"
        else:
            blocked=None
        lack=[f for f in edge["fields"] if state["facts"].get(f) is None or f in state["disputed"]]
        transitions.append({"from":current,"to":target["id"],"title":target["title"],"kind":target["kind"],
                            "status":"requires_reason" if blocked=="reason_required" else "blocked" if blocked else "available",
                            "blocked_by":blocked,"roles":edge["roles"],"evidence":edge["evidence"],
                            "reason_required":edge["reason_required"],"missing_fields":lack,
                            "when":edge.get("when")})
    return {"simulation":True,"stage":current,"role":data["role"],"transitions":transitions}

