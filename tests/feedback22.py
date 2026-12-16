"""Separate exact-response regression after the frozen comparison. Never edit its scores."""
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
from audit20 import ledger, require
from probe22 import cases, pilot, replay, LIMIT
import probe22

OUT = ROOT / "outputs/pilot/feedback22.json"
CODE = "2ebc0251a0a9da8ca4e1134012df7ccc9b9800779c1dcb13e7218df566de07c5"
HINT = ("Для поля «Взрослые» допустимо от 1 до 12. "
        "Уточните значение или напишите, к чему относится число.")


def plan():
    test = cases()[1]
    test["id"] = "hotel_22_range"
    for step in test["turns"][1:]:
        step["ask"] = ["adults"]
    test["turns"].append(dict(text="2", ask=["check_in", "check_out", "children_ages", "rooms"],
                              facts={"category": "Twin", "adults": 2}, mode="auto", stage="intake", reaction=None))
    return test


def evaluate(case, admin, meter):
    # Only this probe has a different expected third response. The tested
    # workflow receives no scripts, grading rules or expected answers.
    original = pilot.pilot_expectations.expected_reply

    def expected(turn, asked):
        if turn is case["turns"][2] and asked == "adults":
            return HINT
        return original(turn, asked)

    with patch.object(pilot.pilot_expectations, "expected_reply", new=expected):
        return replay(case, admin, meter)


def assess(rows):
    result = {}
    for n in pilot.PANELS["core"]:
        row = rows[n]
        target = plan()
        turns, flags = row["turns"], row["context"]
        require(row["id"] == target["id"] and row["profile"] == "hotel" and 0 < len(turns) <= 4,
                "wrong case")
        passed = len(turns) == 4 and all(not t["errors"] and not t["mismatch"] for t in turns)
        require(passed == row["passed"], "inconsistent grade")
        calls = [c for turn in turns for c in turn["calls"]]
        billing = ledger(n, calls)
        require(billing["calls"] <= 12, "call cap")
        if passed:
            require(len(flags) == 4 and row["finished"], "incomplete")
            for i, (t, expected) in enumerate(zip(turns, target["turns"]), 1):
                require(t["step"] == i and t["mode"] == "auto" and t["stage"] == "intake"
                        and t["asked"] in expected["ask"] and not t["quote_kgs"] and not t["reason"]
                        and not t.get("deferred_question") and 0 < len(t["calls"]) <= 3
                        and not t["calls"][0]["verification"]
                        and all(c["status"] == "ok" and c["resolved_model"] == pilot.RATES[n][0]
                                for c in t["calls"]), "unsupported success")
        result[n] = dict(dialogue=passed, billing=billing, goal=passed and flags[1]["dismissed"]
                         and [f["has_prior"] for f in flags] == [False, True, False, False]
                         and turns[1]["calls"][-1]["verification"]
                         and any(c["code"] == "verified" for c in turns[1]["checks"]))
    return result


def sources():
    return [pilot.file_hash(Path(__file__)), *probe22.sources()]


def validate(data):
    require(data["code"] == CODE and data["profiles"] == pilot.APPROVED_PROFILES
            and data["budget_per_provider"] == LIMIT and data["mode"] == "live"
            and data["case"] == pilot.digest(plan()) and data["scripts"] == sources()
            and data["results"] == assess(data["rows"]), "invalid feedback report")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not args.live:
        if OUT.exists():
            data = json.loads(OUT.read_bytes())
            validate(data)
            print(data["results"])
        else:
            print("One case, four turns per model, no API calls")
        return
    if OUT.exists() or not sys.stdin.isatty() or pilot.code_hash() != CODE:
        parser.error("new report, matching release and secure terminal required")
    case, scripts = plan(), sources()
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        keys = {n: getpass(n + " API key: ") for n in pilot.PANELS["core"]}
    require(all(keys.values()) and len(set(keys.values())) == 2, "invalid credentials")
    meters = {n: pilot.Meter(n, v, live=True, max_calls=12, budget=Decimal(LIMIT)) for n,v in keys.items()}
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "configuration changed")
        rows = {n: evaluate(case, admin, meter) for n, meter in meters.items()}
    require(pilot.code_hash() == CODE, "revision changed")
    data = dict(code=CODE, scripts=scripts, time=datetime.now(timezone.utc).isoformat(), mode="live",
                profiles=profiles, case=pilot.digest(case), postgres=postgres, budget_per_provider=LIMIT,
                stopped={n: m.stop for n,m in meters.items()}, rows=rows, results=assess(rows))
    validate(data)
    with OUT.open("x", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    print(data["results"])


if __name__ == "__main__":
    main()
