"""Data-defined intake, independent of persistence, providers, catalogues and industries."""
from dataclasses import dataclass, field, replace

from architecture.profiles.validator import ID, LABEL, TYPES, keys, require, string, valid_value
from .common import Conflict


HANDOFF_REASON = "stage_handoff"


def service_id(config):
    return "intake"


def template(name, code):
    require(name == "general", "template")
    return {"profile": {
        "id": code, "schema_version": 2, "title": "Обращение",
        "fields": [
            {"id": "subject", "title": "Тема", "type": "text", "max_length": 300},
            {"id": "callback", "title": "Перезвонить", "type": "boolean"},
            {"id": "phone", "title": "Телефон", "type": "text", "max_length": 60},
        ],
        "private": ["phone"],
        "steps": [
            {"id": "details", "fields": ["subject", "callback"], "when": None},
            {"id": "connection", "fields": ["phone"], "when": {"field": "callback", "equals": True}},
        ],
    }}


def valid(spec, value):
    # Only primitive value constraints apply here, never provider-specific field semantics.
    return valid_value({**spec, "id": ""}, value)


def validate_resets(rules, parents, private):
    """The field order is a topological order, including inside a step."""
    require(type(rules) is dict and rules.keys() <= parents.keys(), "reset_on_change")
    earlier = set()
    for key, branch in parents.items():
        triggers = rules.get(key, [])
        if key in rules:
            require(type(triggers) is list and triggers and len(triggers) <= len(earlier)
                    and all(type(k) is str and k in earlier and k not in private for k in triggers)
                    and len(set(triggers)) == len(triggers), "reset_on_change.sources")
            # Every trigger must be meaningful on the target's branch.
            path = {None}
            while branch is not None:
                path.add(branch)
                branch = parents[branch[0]]
            require(all(parents[k] in path for k in triggers), "reset_on_change.branch")
        earlier.add(key)


def validate(code, config):
    require(type(config) is dict, "config")
    require(not {"phrases", "assistant"} <= config.keys(),
            "Выберите только один режим — инструкции assistant или словарь phrases.")
    keys(config, {"profile"} | (config.keys() & {"phrases", "assistant", "pipeline"}), "config")
    profile = config["profile"]
    require(type(profile) is dict, "profile")
    keys(profile, {"schema_version", "id", "title", "fields", "steps", "private"}
         | (profile.keys() & {"reset_on_change"}), "profile")
    require(type(profile["schema_version"]) is int and profile["schema_version"] == 2, "schema")
    string(profile["id"], ID, "id")
    require(profile["id"] == code, "code")
    string(profile["title"], LABEL, "title")
    specs, labels = {}, set()
    fields, steps, private = profile["fields"], profile["steps"], profile["private"]
    require(type(fields) is list and 1 <= len(fields) <= 100, "fields")
    for i, spec in enumerate(fields):
        where = f"fields[{i}]"
        require(type(spec) is dict and type(spec.get("type")) is str and spec["type"] in TYPES, where)
        kind = spec["type"]
        keys(spec, {"type", "id", "title"} | TYPES[kind], where)
        string(spec["id"], ID, where)
        string(spec["title"], LABEL, where)
        name = spec["id"]
        normalized = spec["title"].strip().casefold()
        require(name not in specs and normalized not in labels and name not in labels
                and normalized not in specs, where + ".duplicate")
        labels.add(normalized)
        specs[name] = spec
        if kind == "text":
            require(type(spec["max_length"]) is int and 1 <= spec["max_length"] <= 8000, where)
        if kind == "number":
            require(type(spec["min"]) is type(spec["max"]) is int
                    and -10**9 <= spec["min"] <= spec["max"] <= 10**9, where)
        if kind == "choice":
            options = spec["values"]
            require(type(options) is list and 1 <= len(options) <= 100, where)
            for option in options:
                string(option, LABEL, where)
            require(len({v.strip().casefold() for v in options}) == len(options), where)
    require(type(private) is list and all(type(k) is str and k in specs for k in private)
            and len(set(private)) == len(private), "private")
    require(type(steps) is list and 1 <= len(steps) <= 32, "steps")
    parents, stages = {}, {"review", "submitted"}
    stopped = set()
    for i, step in enumerate(steps):
        where = f"steps[{i}]"
        require(type(step) is dict, where)
        keys(step, {"id", "fields", "when"} | (step.keys() & {"title", "action"}), where)
        string(step["id"], ID, where)
        require(step["id"] not in stages, where + ".id")
        stages.add(step["id"])
        if "title" in step:
            string(step["title"], LABEL, where + ".title")
        action = step.get("action", "collect")
        require(action in ("collect", "handoff"), where + ".action")
        condition = step["when"]
        branch = None
        if condition is not None:
            keys(condition, ("field", "equals"), where + ".when")
            key = condition["field"]
            require(type(key) is str and key in parents and key not in private
                    and specs[key]["type"] in ("choice", "boolean")
                    and valid(specs[key], condition["equals"]), where + ".when")
            branch = (key, condition["equals"])
        # A condition also implies every parent condition of its controlling field.
        ancestor = branch
        while ancestor is not None:
            require(ancestor not in stopped, where + ".unreachable")
            ancestor = parents[ancestor[0]]
        require(None not in stopped, where + ".unreachable")
        names = step["fields"]
        if action == "handoff":
            require(branch is not None and names == [], where + ".handoff")
            # If all answers lead to a handoff, the parent branch ends here too.
            while branch is not None:
                stopped.add(branch)
                key = branch[0]
                options = specs[key].get("values", (True, False))
                if not all((key, value) in stopped for value in options):
                    break
                branch = parents[key]
            else:
                stopped.add(None)
            continue
        require(type(names) is list and bool(names), where + ".fields")
        for name in names:
            require(type(name) is str and name in specs and name not in parents, where + ".fields")
            parents[name] = branch
    require(parents.keys() == specs.keys(), "unreachable_fields")
    validate_resets(profile.get("reset_on_change", {}), parents, private)
    if "pipeline" in config:
        from .pipeline import validate as validate_pipeline
        validate_pipeline(profile, config["pipeline"])
    if "assistant" in config:
        from .instructions import validate as validate_instructions
        validate_instructions(profile, config["assistant"])
    if "phrases" in config:
        from ..lab.phrases import validate as validate_phrases
        validate_phrases(profile, config["phrases"])


@dataclass(frozen=True)
class State:
    stage: str
    facts: dict = field(default_factory=dict)
    seq: int = 0
    mode: str = "auto"
    reason: str | None = None
    misses: int = 0


def start(profile):
    return State(profile["steps"][0]["id"])


def active(step, facts):
    cond = step["when"]
    return cond is None or facts.get(cond["field"]) == cond["equals"]


def missing(profile, state):
    for step in profile["steps"]:
        if active(step, state.facts):
            if step.get("action") == "handoff":
                return step["id"], []
            absent = [k for k in step["fields"] if k not in state.facts]
            if absent:
                return step["id"], absent
    return "review", []


def requires_handoff(profile, state):
    return state.mode == "auto" and any(
        step["id"] == state.stage and step.get("action") == "handoff" for step in profile["steps"])


def correct(profile, state, patch):
    specs = {f["id"]: f for f in profile["fields"]}
    require(type(patch) is dict and patch and patch.keys() <= specs.keys(), "patch")
    result = dict(state.facts)
    for name, value in patch.items():
        if value is None:
            result.pop(name, None)
        else:
            require(valid(specs[name], value), "invalid_field")
            result[name] = value
    # Corrections invalidate derived answers, including through an absent intermediate
    # field. First mentions and exact repeats keep previously volunteered answers.
    affected = {key for key in patch if key in state.facts and state.facts[key] != result.get(key)}
    rules = profile.get("reset_on_change", {})
    for step in profile["steps"]:
        enabled = active(step, result)
        for key in step["fields"]:
            if not enabled:
                require(patch.get(key) is None, "inactive_field")
                result.pop(key, None)
            elif not affected.isdisjoint(rules.get(key, ())):
                affected.add(key)
                if key not in patch:
                    result.pop(key, None)
    updated = replace(state, facts=result, misses=0)
    return replace(updated, stage=missing(profile, updated)[0])


def advance(profile, state, kind, payload):
    require(type(payload) is dict, "payload")
    if kind == "take" and state.mode == "waiting" and not payload:
        updated = replace(state, mode="human")
    elif state.mode != "auto":
        raise Conflict("automation_stopped")
    elif kind == "handoff":
        keys(payload, ("reason",), "handoff")
        updated = replace(state, mode="waiting", reason=payload["reason"])
    elif state.stage == "submitted":
        raise Conflict("already_submitted")
    elif requires_handoff(profile, state):
        raise Conflict("handoff_required")
    elif kind == "fields":
        updated = correct(profile, state, payload)
    elif kind == "clarify" and not payload:
        updated = replace(state, misses=state.misses + 1)
    elif kind == "dismiss" and not payload and state.misses and state.stage != "review":
        updated = replace(state, misses=0)
    elif kind == "submit" and not payload:
        if state.stage != "review" or state.misses or missing(profile, state)[0] != "review":
            raise Conflict("not_ready")
        updated = replace(state, stage="submitted")
    else:
        raise ValueError("unknown_event")
    return replace(updated, seq=state.seq + 1)


def next_step(profile, state):
    if state.mode != "auto" or state.stage == "submitted":
        return {"allowed": [], "missing": []}
    stage, absent = missing(profile, state)
    if requires_handoff(profile, state):
        return {"allowed": ["handoff"], "missing": []}
    allowed = ["update", "handoff"]
    if stage == "review" and not state.misses:
        allowed.append("submit")
    return {"allowed": allowed, "missing": absent}


def preview(obj, data, today):
    keys(data, ("action", "steps"), "preview")
    patches = data["steps"]
    require(type(patches) is list and 1 <= len(patches) <= 30, "preview")
    p = obj.draft["profile"]
    state = start(p)
    results = []
    for patch in patches:
        state = advance(p, state, "fields", patch)
        if requires_handoff(p, state):
            state = advance(p, state, "handoff", {"reason": HANDOFF_REASON})
            results.append({"stage": state.stage, "mode": state.mode, "reason": state.reason,
                            **next_step(p, state)})
            break
        results.append({"stage": state.stage, **next_step(p, state)})
    return {"simulation": True, "steps": results, "revision": obj.draft_revision}

