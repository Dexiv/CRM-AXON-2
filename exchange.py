"""Controlled profile exchange: export a published snapshot, preview and import into a draft.

The file carries only the editable parts (workflow, catalog rows, profile fields): no tenant
identifiers, no policy, no assistant. The receiving organization validates the result with
its own validator, so rates tied to another policy or an unreachable stage are refused.
"""
from architecture.profiles.validator import keys, require

FORMAT = "axon-part1-profile"
PARTS = {"pipeline", "catalog", "fields"}


def export_snapshot(code, number, config):
    return {"format": FORMAT, "version": 1, "code": code, "source_version": number,
            "editable": {"pipeline": config.get("pipeline"), "catalog": config["catalog"],
                         "fields": config["profile"]["fields"]}}


def parse_import(data, code):
    """Strict schema: any extra key, a foreign tenant id included, refuses the file."""
    require(type(data) is dict, "exchange")
    keys(data, {"format", "version", "code", "source_version", "editable"}, "exchange")
    require(data["format"] == FORMAT and type(data["version"]) is int and data["version"] == 1, "exchange.format")
    require(type(data["source_version"]) is int and 0 < data["source_version"] < 2**31, "exchange.source_version")
    require(data["code"] == code, "exchange.code")
    editable = data["editable"]
    require(type(editable) is dict, "exchange.editable")
    keys(editable, PARTS, "exchange.editable")
    require(type(editable["pipeline"]) is dict and type(editable["catalog"]) is dict
            and type(editable["fields"]) is list, "exchange.editable")
    return editable


def apply_import(draft, editable):
    """The receiving draft with the editable parts replaced; everything else stays as it is."""
    return {**draft, "pipeline": editable["pipeline"], "catalog": editable["catalog"],
            "profile": {**draft["profile"], "fields": editable["fields"]}}
