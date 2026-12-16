"""Validate a versioned staff workflow independently of chat and service transitions."""
from unicodedata import normalize

from architecture.profiles.validator import ID, LABEL, distinct, keys, require, string
from .instructions import public_field


def _reachable(graph, seeds):
    seen = set(seeds)
    pending = list(seen)
    while pending:
        for target in graph[pending.pop()]:
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return seen


def _condition(condition, public, path):
    keys(condition, {"field", "equals"}, path)
    name, value = condition["field"], condition["equals"]
    require(type(name) is str and name in public, path + ".field")
    spec = public[name]
    require((spec["type"] == "boolean" and type(value) is bool) or
            (spec["type"] == "choice" and type(value) is str and value in spec["values"]),
            path + ".equals")


def validate(profile, pipeline):
    """The caller validates the service profile first. Never mutate its stored config."""
    keys(pipeline, {"initial", "stages", "transitions"}, "pipeline")
    initial, stages, transitions = pipeline["initial"], pipeline["stages"], pipeline["transitions"]
    require(type(stages) is list and 2 <= len(stages) <= 32, "pipeline.stages")
    require(type(transitions) is list and 1 <= len(transitions) <= 128, "pipeline.transitions")
    kinds, titles = {}, set()
    for i, stage in enumerate(stages):
        path = f"pipeline.stages[{i}]"
        keys(stage, {"id", "title", "kind"}, path)
        name, title, kind = stage["id"], stage["title"], stage["kind"]
        string(name, ID, path + ".id")
        string(title, LABEL, path + ".title")
        label = " ".join(normalize("NFKC", title).casefold().split())
        require(name not in kinds and label not in titles, path + ".duplicate")
        require(kind in ("open", "completed", "lost"), path + ".kind")
        kinds[name] = kind
        titles.add(label)
    require(type(initial) is str and kinds.get(initial) == "open", "pipeline.initial")

    public = {spec["id"]: spec for spec in profile["fields"]
              if public_field(spec, profile.get("private", ()))}
    forward = {key: set() for key in kinds}
    reverse = {key: set() for key in kinds}
    required = {"from", "to", "roles", "fields", "evidence", "reason_required"}
    for i, edge in enumerate(transitions):
        path = f"pipeline.transitions[{i}]"
        require(type(edge) is dict, path)
        keys(edge, required | (edge.keys() & {"when"}), path)
        start, end = edge["from"], edge["to"]
        require(type(start) is str and start in kinds and type(end) is str and end in kinds,
                path + ".reference")
        require(start != end and end not in forward[start], path + ".duplicate")
        distinct(edge["roles"], {"employee", "admin"}, path + ".roles")
        require(edge["roles"], path + ".roles")
        distinct(edge["fields"], public, path + ".fields")
        require(edge["evidence"] in ("none", "submitted"), path + ".evidence")
        require(type(edge["reason_required"]) is bool, path + ".reason_required")
        if "when" in edge:
            _condition(edge["when"], public, path + ".when")
        if kinds[end] == "completed":
            require(edge["evidence"] == "submitted", path + ".evidence")
        if kinds[end] == "lost":
            require(edge["reason_required"], path + ".reason_required")
        if kinds[start] != "open":
            require(kinds[end] == "open" and edge["roles"] == ["admin"] and edge["reason_required"],
                    path + ".reopen")
        forward[start].add(end)
        reverse[end].add(start)

    # Check topology only. Actual permissions, evidence and facts are checked at execution.
    outcomes = {name for name, kind in kinds.items() if kind != "open"}
    require(_reachable(forward, {initial}) == kinds.keys(), "pipeline.unreachable")
    require(_reachable(reverse, outcomes) == kinds.keys(), "pipeline.no_outcome")


def blocked(edge, kind, *, facts, submitted, unresolved, disputed=(), pending=False):
    if pending:
        return "interpretation_pending"
    if unresolved and (kind != "open" or edge["evidence"] == "submitted"):
        return "operation_unresolved"
    if edge["evidence"] == "submitted" and not submitted:
        return "submission_required"
    if any(facts.get(key) is None or key in disputed for key in edge["fields"]):
        return "missing_fields"
    if condition := edge.get("when"):
        key, expected = condition["field"], condition["equals"]
        value = facts.get(key)
        if key in disputed or type(value) is not type(expected) or value != expected:
            return "condition_not_met"
    return None


def options(graph, current, role, **state):
    stages = {stage["id"]: stage for stage in graph["stages"]}
    available, unavailable = [], []
    for edge in graph["transitions"]:
        if current != edge["from"] or role not in edge["roles"]:
            continue
        target = stages[edge["to"]]
        option = {"to": target["id"], "title": target["title"], "kind": target["kind"],
                  "reason_required": edge["reason_required"]}
        if reason := blocked(edge, target["kind"], **state):
            unavailable.append({**option, "blocked_by": reason})
        else:
            available.append(option)
    return {"available": available, "unavailable": unavailable}


def preview(config, data, valid):
    """Check a single hypothetical snapshot. Does not issue receipts or run actions."""
    keys(data, {"action", "revision", "stage", "role", "fields", "submitted", "unresolved"}, "preview")
    graph, profile = config.get("pipeline"), config["profile"]
    require(graph and any(s["id"] == data["stage"] for s in graph["stages"]), "pipeline.stage")
    require(data["role"] in ("admin", "employee"), "pipeline.role")
    require(type(data["submitted"]) is bool and type(data["unresolved"]) is bool, "pipeline.state")
    public = {f["id"]: f for f in profile["fields"] if public_field(f, profile.get("private", ()))}
    fields = data["fields"]
    require(type(fields) is dict and all(k in public and valid(public[k], v) for k, v in fields.items()),
            "pipeline.fields")
    result = options(graph, data["stage"], data["role"], facts=fields,
                     submitted=data["submitted"], unresolved=data["unresolved"])
    return {"simulation": True, "revision": data["revision"], "stage": data["stage"], **result}
