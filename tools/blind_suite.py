"""Sealed live-only multilingual inputs. Inspect the expected output locally, never send it."""
from hashlib import sha256
import json

from axon.core.openai_provider import _public_text
from tools import dialogue_suite, pilot_expectations
from tools.context_eval import file_hash

BANKS = {
    "hotel": ("766881e568f05893d987874aafcf69f4318f5e88899e72390fd2bc7d0c171e61", 20),
    "sport": ("6dfdb1641a62b1c13b8dbd64faf5a908485e2c3714c6a222995b0392cbd0d9bb", 21),
}
FRESH_BANKS = {
    "hotel": ("9d9390ab7fc4be260f3554502dca258441187f044789b7f8ada30ccca1632a5a", 13),
    "sport": ("14935eb271acc1e493b37ee43d55973491003b5fbdbd8747227e28198f6e082e", 14),
}
LANGUAGES = {"ky", "ru", "en", "mixed"}
STYLES = {"casual", "neutral"}


def path(profile, fresh=False):
    prefix = "fresh20" if fresh else "blind19"
    return dialogue_suite.ROOT / f"{prefix}_{profile}.json"


def check_case(case, profile, fresh=False):
    if (case.keys() != {"id", "language", "style", "turns", "profile"} or case["profile"] != profile
            or case["style"] not in STYLES or case["language"] not in LANGUAGES):
        raise ValueError("blind case")
    required = {"text", "mode", "ask", "facts", "stage"}
    for step in case["turns"]:
        if not required <= step.keys() <= required | {"reaction", "handoff_reason", "quote_kgs"}:
            raise ValueError("unapproved blind annotation")
        _public_text(step["text"])
    dialogue_suite.bind(case, version="20" if fresh else "19")
    for step in case["turns"]:
        for key in step["ask"] or [None]:
            if bool(pilot_expectations.expected_reply(step, key)) != (step["mode"] == "auto"):
                raise ValueError("missing reply expectation")


def read(fresh=False):
    groups, hashes = [], {}
    banks = FRESH_BANKS if fresh else BANKS
    size = 4 if fresh else 6
    for profile, (expected, count) in banks.items():
        raw = path(profile, fresh).read_bytes().replace(b"\r\n", b"\n")
        if sha256(raw).hexdigest() != expected:
            raise ValueError("blind bank changed")
        data = json.loads(raw)
        cases = data["cases"]
        if (data["version"] != 1 or len(cases) != size or {c["language"] for c in cases} != LANGUAGES
                or {c["style"] for c in cases} != STYLES or sum(len(c["turns"]) for c in cases) != count):
            raise ValueError("blind bank shape")
        for case in cases:
            check_case(case, profile, fresh)
        groups.append(cases)
        hashes[profile] = expected
    ordered = [case for pair in zip(*groups, strict=True) for case in pair]
    if len({case["id"] for case in ordered}) != len(ordered):
        raise ValueError("duplicate blind case")
    return ordered, hashes


def unchanged(hashes, fresh=False):
    banks = FRESH_BANKS if fresh else BANKS
    return hashes.keys() == banks.keys() and all(
        hashes[k] == expected == file_hash(path(k, fresh)) for k, (expected, _) in banks.items())

