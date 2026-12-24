"""Admin authoring of the staff workflow. Only config["pipeline"] may change.

Mirrors axon.builder: everything outside the editable part must stay equal to the
original, so the editor cannot alter the profile, catalog, policy or assistant.
"""
from architecture.profiles.validator import require

EDITABLE = frozenset({"pipeline"})


def outside(config):
    return {key: value for key, value in config.items() if key not in EDITABLE}


def check_boundary(original, candidate):
    require(type(candidate) is dict, "config")
    require(outside(original) == outside(candidate), "funnel.hidden")
    require(type(candidate.get("pipeline")) is dict, "pipeline")


def reachability(graph):
    """Which stages make the topology fail, computed like core.pipeline.validate.

    Uses the validator's own traversal so the editor and the server cannot disagree.
    """
    from axon.core.pipeline import _reachable
    kinds = {stage["id"]: stage["kind"] for stage in graph["stages"]}
    forward = {key: set() for key in kinds}
    reverse = {key: set() for key in kinds}
    for edge in graph["transitions"]:
        if edge["from"] in kinds and edge["to"] in kinds:
            forward[edge["from"]].add(edge["to"])
            reverse[edge["to"]].add(edge["from"])
    start = {graph["initial"]} if graph["initial"] in kinds else set()
    outcomes = {key for key, kind in kinds.items() if kind != "open"}
    return {"unreachable": sorted(kinds.keys() - _reachable(forward, start)),
            "no_outcome": sorted(kinds.keys() - _reachable(reverse, outcomes))}


TOPOLOGY = {"pipeline.unreachable": "unreachable", "pipeline.no_outcome": "no_outcome"}


def diagnose(code, original, candidate, validate):
    """Dry run of save. The result is data for the editor, not an HTTP error."""
    try:
        check_boundary(original, candidate)
        validate(code, candidate)
    except ValueError as error:
        message = str(error)[:160]
        stages = reachability(candidate["pipeline"])[TOPOLOGY[message]] if message in TOPOLOGY else []
        return {"ok": False, "error": message, "stages": stages}
    return {"ok": True}


def public_fields(profile):
    """Inputs a transition may require or test, as the server's public_field decides."""
    from axon.core.instructions import public_field
    private = profile.get("private", ())
    return [{key: spec[key] for key in ("id", "title", "type", "values") if key in spec}
            for spec in profile["fields"] if public_field(spec, private)]
