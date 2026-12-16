"""Frozen pre-registered trial. No retries of a failed message, no customer data."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from getpass import GetPassWarning, getpass
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bank23
from audit20 import require
from tools import model_pilot as pilot

CODE = "8e7a4e8c29528e51e5bfb5ef2f32e2a253c3533ec984b237cdc71c2f55682940"
BANK = "8032fb3e558bd4933aa8c34d65aab0517c50eac7c10967ee327a89990a8ee3b7"
FRESH = "731a85cc7beae7115ce51dd3dcd721ed3088f2769745b403ef1a985fa5b55358"
BUDGET = {"new": "0.045", "trial20": "0.095"}
ALLOWANCE = {"new": 3, "trial20": 6}
PANEL = ("openai", "anthropic")


def plan(group, offline=False):
    require(pilot.PANELS["core"] == PANEL, "unexpected models")
    if group == "new":
        cases = bank23.cases()
        require(pilot.digest(cases) == FRESH and pilot.file_hash(Path(bank23.__file__)) == BANK,
                "changed scenarios")
        if offline:
            cases = bank23.scripted()
            require(pilot.digest(cases) == "c5d71185f8e3b5ac8e62e57f28eedd13182fae89a2790e47febbbe959afc2e17",
                    "changed offline reference")
    else:
        require(not offline and group == "trial20", "unknown run")
        cases = pilot.read_suite(group)[0]
    for case in cases:
        for turn in case["turns"]:
            require(offline or "script" not in turn, "script in live trial")
            pilot.openai_provider._public_text(turn["text"])
    settings = dict(code=CODE, group=group, cases=pilot.digest(cases), script=pilot.file_hash(Path(__file__)),
                    models={n: pilot.RATES[n][0] for n in PANEL}, budget_per_provider=BUDGET[group],
                    timeout_allowance=ALLOWANCE[group], max_calls=3 * sum(len(c["turns"]) for c in cases))
    return cases, settings


def measure(case, admin, meter):
    clock = pilot.DialogueClock()
    with patch("django.utils.timezone.now", new=clock), \
         patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="pilot-only"), \
         patch.object(pilot.openai_provider, "_post", new=meter.request):
        return pilot.dialogue(case, admin, meter, 1, clock=clock)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=BUDGET)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    cases, settings = plan(args.group, not args.live)
    out = ROOT / "outputs/pilot" / ("trial23-" + args.group + ".json")
    require(pilot.code_hash() == CODE, "wrong build")
    if args.live:
        require(sys.stdin.isatty() and not out.exists(), "secure terminal and new run required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            keys = {n: getpass(n + " API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "invalid credentials")
    else:
        keys = dict.fromkeys(PANEL, "offline")
    meters = {n: pilot.Meter(n, k, live=args.live, max_calls=settings["max_calls"],
                             budget=Decimal(BUDGET[args.group])) for n, k in keys.items()}
    for meter in meters.values():
        meter.timeout_allowance = ALLOWANCE[args.group]
    rows = {n: [] for n in meters}
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "profiles changed")
        for i, case in enumerate(cases):
            for name in pilot.provider_order(meters, i, 0, "trial20"):
                if not meters[name].stop:
                    rows[name].append(measure(case, admin, meters[name]))
                    if meters[name].stop == "side_effect":
                        raise ValueError("unexpected action")
    require(pilot.code_hash() == CODE and settings == plan(args.group, not args.live)[1], "code changed")
    if args.live:
        result = dict(settings, mode="live", profiles=profiles, postgres=postgres,
                      time=datetime.now(timezone.utc).isoformat(), rows=rows,
                      stopped={n: m.stop for n, m in meters.items()})
        with out.open("x", encoding="utf8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
    for n, m in meters.items():
        print(n, len(rows[n]), len(m.calls), m.stop, m.spent, [r["id"] for r in rows[n] if not r["passed"]])
        if not args.live:
            for row in rows[n]:
                for turn in row["turns"]:
                    if turn["errors"]:
                        print(row["id"], turn["step"], turn["errors"], turn["asked"], turn["checks"])
            require(len(rows[n]) == len(cases) and all(r["passed"] for r in rows[n]), "rehearsal failed")


if __name__ == "__main__":
    main()
