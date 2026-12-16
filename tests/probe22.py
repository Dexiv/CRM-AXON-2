"""0.22 live replay of the two 0.21 calendar cases with explicit source checks."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from getpass import GetPassWarning, getpass
import json
from pathlib import Path
import sys
from unittest.mock import patch
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from audit20 import require
import period21
from period21 import pilot, cases, measure, LIMIT
from axon.core import reasoning

OUT = ROOT / "outputs/pilot/period22.json"
CODE = "3f2b4ac1d1635383bf4c611983d02dd74f83edaaacd64c48c1ada301b3b394f4"


def replay(case, admin, meter):
    original = reasoning.interpret
    events = []

    def observe(packet, *args, **kwargs):
        result = original(packet, *args, **kwargs)
        events.append(dict(has_prior=bool(packet.get("clarification")),
                           dismissed=bool(result.dismissed)))
        return result

    with patch.object(reasoning, "interpret", new=observe):
        row = measure(case, admin, meter)
    return dict(row, context=events)


def assess(rows):
    result = period21.assess(rows)
    for name, group in rows.items():
        for i, row in enumerate(group):
            flags = row["context"]
            require(len(flags) == len(row["evidence"])
                    and all(type(f["has_prior"]) is bool and type(f["dismissed"]) is bool for f in flags),
                    "missing context observations")
            for event, turn in zip(flags, row["turns"]):
                if event["dismissed"]:
                    require(event["has_prior"] and len(turn["calls"]) == 2
                            and turn["calls"][-1]["verification"]
                            and any(c["code"] == "verified" for c in turn["checks"]),
                            "dismissal without independent reading")
            stats = result[name]["attempts"][row["id"]]
            stats["explicit_dismissal"] = len(flags) >= 2 and flags[1]["dismissed"]
            stats["checked_goal"] = (stats["goal"] and flags[1]["has_prior"]
                                     and flags[2]["has_prior"] is (i == 0)
                                     and flags[1]["dismissed"] is (i == 1))
    return result


def sources():
    return [pilot.file_hash(Path(path)) for path in (__file__, period21.__file__, period21.probe21.__file__)]


def validate(data):
    require(data["code"] == CODE and data["scripts"] == sources()
            and data["profiles"] == pilot.APPROVED_PROFILES and data["mode"] == "live"
            and data["budget_per_provider"] == LIMIT and data["cases"] == pilot.digest(cases())
            and data["results"] == assess(data["rows"])
            and all(data["stopped"][n] or len(data["rows"][n]) == 2 for n in pilot.PANELS["core"]),
            "inconsistent 0.22 probe")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not args.live:
        if not OUT.exists():
            print("2 cases, 6 turns per model, no API calls")
            return
        data = json.loads(OUT.read_bytes())
        validate(data)
        print(json.dumps(data["results"], indent=2))
        return
    if OUT.exists() or pilot.code_hash() != CODE or not sys.stdin.isatty():
        parser.error("requires frozen code, secure terminal and no prior report")
    plan, scripts = cases(), sources()
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        keys = {n: getpass(n + " API key: ") for n in pilot.PANELS["core"]}
    require(all(keys.values()) and len(set(keys.values())) == 2, "invalid credentials")
    meters = {n: pilot.Meter(n, v, live=True, max_calls=18, budget=Decimal(LIMIT)) for n,v in keys.items()}
    for meter in meters.values():
        meter.timeout_allowance = 1
    rows = {n: [] for n in meters}
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "configuration changed")
        for i, case in enumerate(plan):
            for n in pilot.provider_order(meters, i, 0, "trial20"):
                if not meters[n].stop:
                    rows[n].append(replay(case, admin, meters[n]))
    require(pilot.code_hash() == CODE, "revision changed")
    result = dict(code=CODE, scripts=scripts, time=datetime.now(timezone.utc).isoformat(),
                  mode="live", profiles=profiles, cases=pilot.digest(plan), postgres=postgres,
                  budget_per_provider=LIMIT, stopped={n: m.stop for n,m in meters.items()},
                  rows=rows, results=assess(rows))
    validate(result)
    with OUT.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(result["results"])


if __name__ == "__main__":
    main()

