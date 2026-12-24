"""Reachability of successful outcomes for one immutable fact/role snapshot."""
from collections import deque

from architecture.profiles.validator import keys, require
from axon.core import pipeline
from axon.core.instructions import public_field


def public_inputs(profile):
    return {f["id"]: f for f in profile["fields"]
            if public_field(f, profile.get("private", ()))}


def snapshot(data, profile, valid):
    require(type(data) is dict, "example")
    keys(data, {"role", "facts", "submitted", "pending", "unresolved", "disputed"}, "example")
    require(data["role"] in ("employee", "admin"), "role")
    for flag in ("submitted", "unresolved", "pending"):
        require(type(data[flag]) is bool, flag)
    fields = public_inputs(profile)
    facts = data["facts"]
    require(type(facts) is dict and all(k in fields and valid(fields[k], v)
                                        for k, v in facts.items()), "facts")
    disputed = data["disputed"]
    require(type(disputed) is list and len(disputed) <= len(fields)
            and all(type(k) is str and k in fields for k in disputed), "disputed")
    return {k: v for k, v in data.items() if k != "role"}


def trace(graph, role, state):
    """Validated graph. Never cross a loss or use an administrative reopening."""
    if graph is None:
        return {"path": None, "stops": [], "steps": [], "enabled": False, "structural": False}
    kinds = {s["id"]: s["kind"] for s in graph["stages"]}
    outgoing = {s: [] for s in kinds}
    parents = {s: [] for s in kinds}
    for edge in graph["transitions"]:
        src, dst = edge["from"], edge["to"]
        if kinds[src] == "open" and kinds[dst] != "lost":
            outgoing[src].append(dst)
            parents[dst].append(src)
    possible = {s for s in kinds if kinds[s] == "completed"}
    frontier = list(possible)
    while frontier:
        for src in parents[frontier.pop()]:
            if src not in possible:
                possible.add(src)
                frontier.append(src)

    start = graph["initial"]
    queue = deque([[start]])
    reached = {start}
    stops, steps = [], []
    shortest = None
    while queue:
        path = queue.popleft()
        src = path[-1]
        opts = pipeline.options(graph, src, role, **state)
        allowed = {x["to"] for x in opts["available"]}
        refused = {x["to"]: x["blocked_by"] for x in opts["unavailable"]}
        for dst in sorted(outgoing[src]):
            if dst not in possible:
                continue
            if dst not in allowed:
                stops.append({"from": src, "to": dst, "reason": refused.get(dst, "role_excluded")})
                continue
            steps.append([src, dst])
            if dst in reached:
                continue
            reached.add(dst)
            if kinds[dst] == "completed":
                if shortest is None:
                    shortest = path + [dst]
            else:
                queue.append(path + [dst])
    # structural: some completion is reachable from the start when roles and facts are ignored.
    return {"path": shortest, "enabled": True, "steps": steps, "structural": start in possible,
            "stops": [] if shortest else [x for x in stops if x["to"] not in reached]}


def compare(active, draft, role, state):
    old = trace(active, role, state)
    new = trace(draft, role, state)
    if not old["enabled"]:
        status = "first"
    elif old["path"] and not new["path"]:
        status = "lost"
    elif not old["path"] and new["path"]:
        status = "gained"
    elif not new["path"]:
        # Still blocked, but the reachable part may have grown or shrunk: that is a change too.
        status = "blocked" if sorted(old["steps"]) == sorted(new["steps"]) else "access_changed"
    elif old["path"] != new["path"]:
        status = "rerouted"
    elif sorted(old["steps"]) != sorted(new["steps"]):
        status = "access_changed"
    else:
        status = "same"
    before, after = {tuple(s) for s in old["steps"]}, {tuple(s) for s in new["steps"]}
    links = {"added": [list(s) for s in sorted(after - before)], "removed": [list(s) for s in sorted(before - after)]}
    return {"status": status, "before": old, "after": new, "links": links}
