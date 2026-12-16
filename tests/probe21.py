"""Three synthetic follow-ups. Keep this targeted check separate from trial20."""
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
from audit20 import ledger, require
from probe20 import step, probes as originals
from tools import model_pilot as pilot
from axon.core import reasoning

CODE = "8e73978b288e666d40edeb2a9598af5b4fbf11e8052dc84be0f93fa53c69779f"
OUT = ROOT / "outputs/pilot/probe21.json"
LIMIT = "0.015"


def probes():
    apparel, sport = originals()
    apparel["id"] = "apparel_21_add"
    apparel["turns"][1]["text"] = "А, и ещё Самовывоз, пожалуйста"
    sport["id"] = "sport_21_add"
    sport["turns"][1]["text"] = "Анан дагы, эки киши, please"
    extra = {"children_ages": "none"}
    final = step("2027", dict(extra, check_in="2027-02-10", check_out="2027-02-12"), "intake")
    final["ask"] = ["adults", "rooms"]
    hotel = dict(id="hotel_21_period", profile="hotel", turns=[
        step("С 10 по 12 февраля", {}, "intake", "check_in"),
        step("И ещё, без детей, спасибо", extra, "intake", "check_in"), final])
    for case in (hotel, sport, apparel):
        for turn in case["turns"]:
            pilot.openai_provider._public_text(turn["text"])
    return [hotel, sport, apparel]


def measure(case, admin, meter):
    clock = pilot.DialogueClock()
    original = reasoning.interpret
    evidence = []

    def observe(packet, *args, **kwargs):
        result = original(packet, *args, **kwargs)
        evidence.append(dict(verified_supplement=result.verified_supplement,
                             coverage_gap=result.coverage_gap,
                             period_source=packet.get("clarification", {}).get("text") == case["turns"][0]["text"]))
        return result

    with patch("django.utils.timezone.now", new=clock), \
         patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="pilot-only"), \
         patch.object(pilot.openai_provider, "_post", new=meter.request), \
         patch.object(reasoning, "interpret", new=observe):
        row = pilot.dialogue(case, admin, meter, 1, clock=clock)
    return dict(row, evidence=evidence)


def assess(rows):
    results = {}
    for name in pilot.PANELS["core"]:
        group = rows[name]
        require(len(group) <= len(probes()), "unexpected probe")
        attempts = {}
        for index, case in enumerate(probes()):
            if index >= len(group):
                attempts[case["id"]] = None
                continue
            row = group[index]
            require((row["id"], row["profile"]) == (case["id"], case["profile"]), "wrong order")
            turns, evidence = row["turns"], row["evidence"]
            correct = len(turns) == 3 and all(not t["errors"] and not t["mismatch"] for t in turns)
            require(row["passed"] == correct and len(turns) <= 3 and len(evidence) <= len(turns),
                    "invalid outcome")
            if correct:
                require(row["finished"] and len(evidence) == 3, "missing observation")
                for i, (turn, target, flags) in enumerate(zip(turns, case["turns"], evidence), 1):
                    calls = turn["calls"]
                    require(0 < len(calls) <= 3 and calls[0]["verification"] is False
                            and all(c["status"] == "ok" and c["resolved_model"] == pilot.RATES[name][0]
                                    for c in calls), "no successful model call")
                    require(turn["step"] == i and turn["mode"] == "auto" and not turn["reason"]
                            and turn["stage"] == target["stage"] and turn["quote_kgs"] == target.get("quote_kgs")
                            and all(type(v) is bool for v in flags.values()), "wrong observation")
                    if flags["verified_supplement"]:
                        require(not flags["coverage_gap"] and calls[-1]["verification"]
                                and any(c["code"] == "verified" for c in turn["checks"]), "missing second read")
                    if turn.get("deferred_question"):
                        require(index > 0 and i == 2 and not turn["asked"]
                                and target["ask"] == [turn["deferred_question"]] == [turns[0]["asked"]],
                                "invalid deferral")
                    else:
                        require(turn["asked"] in (target["ask"] or [None]), "invalid question")
            goal = correct and len(evidence) == 3 and (
                evidence[2]["period_source"] if index == 0 else (
                    turns[0]["asked"] == turns[1].get("deferred_question") == case["turns"][0]["ask"][0]
                    and not turns[1]["asked"]))
            attempts[case["id"]] = dict(dialogue=correct, goal=goal, double_read=len(evidence) >= 2
                                        and evidence[1]["verified_supplement"])
        billing = ledger(name, [c for row in group for t in row["turns"] for c in t["calls"]])
        require(billing["calls"] <= 27, "too many calls")
        results[name] = dict(attempts=attempts, billing=billing)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    cases = probes()
    script = pilot.file_hash(Path(__file__))
    if not args.live:
        if not OUT.exists():
            print("3 cases, 9 turns per model, no API calls")
            return
        result = json.loads(OUT.read_bytes())
        require(result["code"] == CODE and result["script"] == script
                and result["profiles"] == pilot.APPROVED_PROFILES and result["mode"] == "live"
                and result["cases"] == pilot.digest(cases) and result["results"] == assess(result["rows"])
                and result["budget_per_provider"] == LIMIT
                and all(result["stopped"][n] or len(result["rows"][n]) == 3 for n in pilot.PANELS["core"]),
                "incompatible probe")
        print(json.dumps(result["results"], indent=2))
        return
    if OUT.exists() or pilot.code_hash() != CODE or not sys.stdin.isatty():
        parser.error("requires frozen code, secure input and no prior report")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        keys = {n: getpass(n + " API key: ") for n in pilot.PANELS["core"]}
    require(all(keys.values()) and len(set(keys.values())) == 2, "invalid credentials")
    meters = {n: pilot.Meter(n, v, live=True, max_calls=27, budget=Decimal(LIMIT)) for n,v in keys.items()}
    for meter in meters.values():
        meter.timeout_allowance = 1
    rows = {n: [] for n in meters}
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "profiles changed")
        for index, case in enumerate(cases):
            for name in pilot.provider_order(meters, index, 0, "trial20"):
                if not meters[name].stop:
                    rows[name].append(measure(case, admin, meters[name]))
    require(pilot.code_hash() == CODE and script == pilot.file_hash(Path(__file__)), "code changed")
    result = dict(code=CODE, mode="live", profiles=profiles, postgres=postgres, cases=pilot.digest(cases),
                  time=datetime.now(timezone.utc).isoformat(), script=script, budget_per_provider=LIMIT,
                  rows=rows, results=assess(rows), stopped={n: m.stop for n, m in meters.items()})
    with OUT.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(result["results"])


if __name__ == "__main__":
    main()

