"""A single continuation, restricted to the untouched suffix of one interrupted trial."""
import argparse
from datetime import datetime, timezone
from getpass import getpass, GetPassWarning
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from audit22 import inspect, pilot, require, continuation
from decimal import Decimal

SUPPLEMENT_LIMIT = Decimal("0.008")
PANEL = ("openai",)
MAIN = ROOT / "outputs/pilot/live-00587b5eafeb.json"
from probe22 import CODE


def plan(path, name):
    cases, inputs = pilot.read_suite("trial20")
    trial, results, source = inspect(MAIN, CODE, cases, inputs)
    require(pilot.file_hash(path) == "d20cb2bf4ad8786c922f7fe82dfbee17e3c6f6f2882f709b504d476c3fa502e5", "wrong source")
    meta, suffix = continuation(path, MAIN, trial, results, cases)
    require(meta["provider"] == name and meta["stopped"] == "provider_error", "wrong suffix")
    trial["rows"][name].extend(suffix)
    require(results[name]["stopped"] == "provider_error", "no provider stop")
    remaining = cases[len(trial["rows"][name]):]
    require(len(remaining) == 1, "no permitted suffix")
    return trial, remaining, 3 * sum(len(case["turns"]) for case in remaining)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("provider", choices=PANEL)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    path, name = args.report, args.provider
    trial, remaining, maximum = plan(path, name)
    fingerprint = pilot.file_hash(path)
    script = pilot.file_hash(Path(__file__))
    target = ROOT / "outputs/pilot" / f"last22-{name}-{fingerprint[:12]}.json"
    print("untouched", len(remaining), "limit", maximum)
    if not args.live:
        return
    require(pilot.code_hash() == CODE and sys.stdin.isatty() and not target.exists(), "invalid run")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        key = getpass(name + " API key: ")
    require(bool(key), "missing credential")
    meter = pilot.Meter(name, key, live=True, max_calls=maximum, budget=SUPPLEMENT_LIMIT)
    meter.timeout_allowance = 2
    rows = []
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == trial["profiles"] and postgres == trial["postgres"], "environment changed")
        for case in remaining:
            if meter.stop:
                break
            clock = pilot.DialogueClock()
            with patch("django.utils.timezone.now", new=clock), \
                 patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="pilot-only"), \
                 patch.object(pilot.openai_provider, "_post", new=meter.request):
                rows.append(pilot.dialogue(case, admin, meter, 1, clock=clock))
    require(pilot.code_hash() == CODE and script == pilot.file_hash(Path(__file__))
            and fingerprint == pilot.file_hash(path), "changed input")
    summary = pilot.summarize(rows, meter, remaining, 1)
    with target.open("x", encoding="utf8") as output:
        json.dump(dict(source=fingerprint, script=script, code=CODE, profiles=profiles, postgres=postgres,
                       time=datetime.now(timezone.utc).isoformat(), budget=str(SUPPLEMENT_LIMIT),
                       max_calls=maximum, summary=summary, rows=rows), output, ensure_ascii=False, indent=2)
    print(target.name, len(rows), summary["passed"], meter.stop)


if __name__ == "__main__":
    main()
