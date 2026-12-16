"""Frozen 0.18 diagnostic conversations. Scripts are offline stimuli, never scoring inputs."""
from hashlib import sha256
import json
from pathlib import Path

from tools import pilot_expectations as checks
from tools.context_eval import file_hash

ROOT = Path(__file__).resolve().parents[1] / "tests"
BANKS = {
    "hotel": ("a4848dbbd88335479852518ce399b41ab33762e77a631274b7617175a9c1eaa2", 21, {"hotel"}),
    "sport": ("b62967dd872cd9ff0a5d9340713f9cae6c635c36a9a90ec62b82cad8c5e6dd2a", 23, {"sport"}),
    "general": ("0d0e2d35e66c5076ea03600e6cf369d647d92b1e1afbdf9865ccdf77d2e27f28", 23,
                {"apparel", "florist"}),
}
REASONS = {"model_handoff", "case_scope_review", "profile_review"}


def path(name):
    return ROOT / f"dialogue18_{name}.json"


def bind(case, *, version="18"):
    """Reject ungraded steps, contradictory or unverifiable expectations before any call."""
    steps = case["turns"]
    if not steps or not case["id"].startswith(case["profile"] + "_" + version + "_"):
        raise ValueError("dialogue id")
    for i, step in enumerate(steps):
        ask, facts, mode = step["ask"], step["facts"], step["mode"]
        waiting = mode == "waiting"
        reference = step.get("reply_to_turn")
        delay = step.get("after_seconds", 0)
        if (not step["text"].strip() or not step["stage"] or mode not in ("auto", "waiting")
                or not isinstance(ask, list) or len(ask) != len(set(ask))
                or not set(ask) <= checks.QUESTIONS.keys() or set(ask).intersection(facts)
                or type(delay) is not int or not 0 <= delay <= 86400
                or (reference is not None and (type(reference) is not int or not 1 <= reference <= i
                                               or not steps[reference - 1]["ask"]))):
            raise ValueError("dialogue step")
        if (waiting and (i != len(steps) - 1 or step.get("handoff_reason") not in REASONS)
                or not waiting and "handoff_reason" in step):
            raise ValueError("dialogue handoff")
        if ("reaction" in step and step["reaction"] not in ("pause", "acknowledge")
                or sum((waiting, bool(ask), "reaction" in step, "quote_kgs" in step)) > 1):
            raise ValueError("dialogue reaction")
        if "quote_kgs" in step:
            if step["stage"] != "offered":
                raise ValueError("dialogue offer")
            if case["profile"] == "hotel" and (facts["rooms"], facts["adults"], facts["children_ages"],
                                                facts.get("category")) == (1, 2, "none", "Twin"):
                step["offer_check"] = checks.OFFERS["hotel"]
            elif case["profile"] == "sport" and facts == {
                    "participants": 2, "service": "yoga", "kind": "membership"}:
                step["offer_check"] = checks.OFFERS["sport_membership_replaces_slot"]
            else:
                raise ValueError("ungraded dialogue offer")
        elif not (waiting or ask or "reaction" in step or step["stage"] == "review"):
            raise ValueError("missing dialogue expectation")
        # Force a distinct reaction oracle even for ordinary updates and handoffs.
        step.setdefault("reaction", None)


def read():
    cases, hashes = [], {}
    for name, (expected, count, profiles) in BANKS.items():
        raw = path(name).read_bytes().replace(b"\r\n", b"\n")
        if sha256(raw).hexdigest() != expected:
            raise ValueError("dialogue bank changed")
        data = json.loads(raw)
        group = data["cases"]
        if (data["version"] != 1 or len(group) != 6 or {c["profile"] for c in group} != profiles
                or sum(len(c["turns"]) for c in group) != count):
            raise ValueError("dialogue bank shape")
        for case in group:
            bind(case)
        hashes[name] = expected
        cases.extend(group)
    return cases, hashes


def unchanged(hashes):
    return hashes.keys() == BANKS.keys() and all(file_hash(path(k)) == h for k, h in hashes.items())

