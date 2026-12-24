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
