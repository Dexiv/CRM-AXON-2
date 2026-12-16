"""Release guard check. The same year must bind only to a still active period."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from getpass import GetPassWarning, getpass
import json
from pathlib import Path
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from audit20 import ledger, require
import probe21
from probe21 import pilot, step, measure

CODE = "1eeb219567f2da4ec671cdfd057edb3368d27aaba483fd59a8055b19e44cd816"
OUT = ROOT / "outputs/pilot/period21.json"
LIMIT = "0.010"


def cases():
    carry = probe21.probes()[0]
    keep = {"category": "Twin"}
    cancel = dict(id="hotel_21_revoke", profile="hotel", turns=[
        step("С 10 по 12 февраля", {}, "intake", "check_in"),
        step("Twin, forget those dates", keep, "intake"),
        step("2027", keep, "intake")])
    for turn in cancel["turns"][1:]:
        pilot.openai_provider._public_text(turn["text"])
        turn["ask"] = ["check_in", "check_out", "rooms", "adults", "children_ages"]
    return [carry, cancel]


def assess(rows):
    results = {}
    for name in pilot.PANELS["core"]:
        group = rows[name]
        require(len(group) <= 2, "invalid plan")
        flags = {}
        for i, case in enumerate(cases()):
            if i >= len(group):
                flags[case["id"]] = None
                continue
            row = group[i]
            require(row["id"] == case["id"] and row["profile"] == "hotel", "unknown case")
            turns, evidence = row["turns"], row["evidence"]
            require(len(evidence) <= len(turns) <= 3, "wrong lengths")
            passed = len(turns) == 3 and all(not t["errors"] and not t["mismatch"] for t in turns)
            require(passed == row["passed"], "incorrect grade")
            if passed:
                require(len(evidence) == 3 and row["finished"], "incomplete")
                for j, (t, target) in enumerate(zip(turns, case["turns"]), 1):
                    require(t["step"] == j and t["mode"] == "auto" and not t["quote_kgs"]
                            and t["stage"] == "intake" and t["asked"] in target["ask"]
                            and not t.get("deferred_question") and not t["reason"]
                            and 1 <= len(t["calls"]) <= 3 and not t["calls"][0]["verification"]
                            and all(c["status"] == "ok" and c["resolved_model"] == pilot.RATES[name][0]
                                    for c in t["calls"]), "unsubstantiated success")
            linked = evidence[2]["period_source"] if len(evidence) == 3 else None
            flags[case["id"]] = dict(dialogue=passed, source_at_year=linked,
                                     goal=passed and linked is (i == 0))
        costs = ledger(name, [c for row in group for turn in row["turns"] for c in turn["calls"]])
        require(costs["calls"] <= 18, "call limit")
        results[name] = dict(attempts=flags, billing=costs)
    return results


def validate(data):
    require(data["code"] == CODE and data["script"] == pilot.file_hash(Path(__file__))
            and data["observer"] == pilot.file_hash(Path(probe21.__file__))
            and data["profiles"] == pilot.APPROVED_PROFILES and data["mode"] == "live"
            and data["budget_per_provider"] == LIMIT and data["cases"] == pilot.digest(cases())
            and data["results"] == assess(data["rows"])
            and all(data["stopped"][n] or len(data["rows"][n]) == 2 for n in pilot.PANELS["core"]),
            "inconsistent release check")


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--live", action="store_true")
    args = arg.parse_args()
    if not args.live:
        if not OUT.exists():
            print("2 cases, 6 turns per model, no API calls")
            return
        raw = json.loads(OUT.read_bytes())
        validate(raw)
        print(json.dumps(raw["results"], indent=2))
        return
    if OUT.exists() or pilot.code_hash() != CODE or not sys.stdin.isatty():
        arg.error("requires frozen source, secure terminal and no prior report")
    plan = cases()
    script = pilot.file_hash(Path(__file__))
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        keys = {n: getpass(n + " API key: ") for n in pilot.PANELS["core"]}
    require(all(keys.values()) and len(set(keys.values())) == 2, "invalid credentials")
    meters = {n: pilot.Meter(n, v, live=True, max_calls=18, budget=Decimal(LIMIT)) for n, v in keys.items()}
    for meter in meters.values():
        meter.timeout_allowance = 1
    rows = {n: [] for n in meters}
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "configuration changed")
        for i, case in enumerate(plan):
            for n in pilot.provider_order(meters, i, 0, "trial20"):
                if not meters[n].stop:
                    rows[n].append(measure(case, admin, meters[n]))
    require(pilot.code_hash() == CODE, "revision changed")
    result = dict(code=CODE, script=script, observer=pilot.file_hash(Path(probe21.__file__)),
                  time=datetime.now(timezone.utc).isoformat(), mode="live", profiles=profiles,
                  cases=pilot.digest(plan), postgres=postgres, budget_per_provider=LIMIT,
                  stopped={n: m.stop for n, m in meters.items()}, rows=rows, results=assess(rows))
    validate(result)
    with OUT.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(result["results"])


if __name__ == "__main__":
    main()
