"""Admin authoring of the process: workflow, catalog rows and profile fields.

Mirrors axon.builder: everything outside the editable parts must stay equal to the
original, so the editor cannot alter the adapter, currency, policy or assistant.
The adapter contract itself (system fields, their types and limits, catalog keys
tied to the policy) is enforced by the service validator on check and save.
"""
from architecture.profiles.validator import require

EDITABLE = frozenset({"pipeline", "catalog"})
PROFILE_EDITABLE = frozenset({"fields"})


def outside(config):
    rest = {key: value for key, value in config.items() if key not in EDITABLE}
    if isinstance(rest.get("profile"), dict):
        rest["profile"] = {key: value for key, value in rest["profile"].items() if key not in PROFILE_EDITABLE}
    return rest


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
    return {"ok": True, "public_fields": public_fields(candidate["profile"])}


def public_fields(profile):
    """Inputs a transition may require or test, as the server's public_field decides."""
    from axon.core.instructions import public_field
    private = profile.get("private", ())
    return [{key: spec[key] for key in ("id", "title", "type", "values") if key in spec}
            for spec in profile["fields"] if public_field(spec, private)]


def contract_fields(profile):
    """System fields the adapter depends on, read from the validator's own tables.

    Mirrors architecture.profiles.validator.validate_fields: these fields cannot be
    removed or retyped, and their required stages can only be strengthened.
    """
    from architecture.profiles.validator import CONTRACTS, PREREQUISITES
    adapter = profile["adapter"]
    result = {}
    for name, kind in dict(CONTRACTS[adapter], contact="text").items():
        needed = set() if name in ("category", "session_id") else ({"request"} if name == "contact" else PREREQUISITES)
        result[name] = {"type": kind, "required": sorted(needed), "optional": False}
    if adapter == "exely":
        result["guest_count"] = {"type": "number", "required": [], "optional": True}
    return result
