"""Recompute coverage, token costs and a scenario budget locally. Never makes API calls."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from tools import model_pilot as pilot
from tools.pilot_meter import price, COUNTS


def compare(first, second):
    """Compare identical plans, never silently drop failures or count skipped turns as correct."""
    for key in ("profiles", "blind_banks", "clock", "suite", "smoke"):
        if first[key] != second[key]:
            raise ValueError("different plans")
    if first["smoke"] or first["time"] == second["time"]:
        raise ValueError("need two distinct full-size runs")
    expected = {case["id"]: (case["profile"], len(case["turns"])) for case in pilot.read_suite("blind")[0]}
    pairs = {}
    for vendor in pilot.PANELS["core"]:
        sides = []
        for data in (first, second):
            rows = data["rows"][vendor]
            if len(rows) != len(expected) or {row["id"] for row in rows} != expected.keys():
                raise ValueError("missing or duplicate scenario")
            passed = set()
            for row in rows:
                profile, length = expected[row["id"]]
                turns = row["turns"]
                if (row["repeat"] != 1 or row["profile"] != profile or not row["finished"]
                        or not 0 < len(turns) <= length
                        or [t["step"] for t in turns] != list(range(1, len(turns) + 1))
                        or row["passed"] != (len(turns) == length and all(not t["errors"] for t in turns))):
                    raise ValueError("invalid scenario outcome")
                if row["passed"]:
                    passed.add(row["id"])
            sides.append(passed)
        before, after = sides
        pairs[vendor] = dict(both=sorted(before & after), gained=sorted(after - before),
                             lost=sorted(before - after), neither=sorted(expected.keys() - before - after))
    return pairs


def audit(data):
    cases, meta = pilot.read_suite("blind", data["smoke"])
    if (data["mode"] != "live" or data["profiles"] != pilot.APPROVED_PROFILES
            or any(data[k] != value for k, value in meta.items())
            or set(data["rows"]) != set(pilot.PANELS["core"])):
        raise ValueError("unrecognized pilot configuration")
    results = {}
    if "continuation" in data:
        src = ROOT / "outputs/pilot/live-2e508fb14058.json"
        source = json.loads(src.read_bytes())
        record = data.get("first_continuation", data["continuation"])
        if "first_continuation" in data:
            middle = ROOT / "outputs/pilot/continued-2e508fb14058.json"
            prior = json.loads(middle.read_bytes())
            last = data["continuation"]
            if (pilot.file_hash(middle) != last["source"] or last["skipped_existing"] != 8
                    or last["script"] != pilot.file_hash(ROOT / "tests/continue_blind19.py")
                    or record != prior["continuation"] or data["rows"]["openai"][:8] != prior["rows"]["openai"]):
                raise ValueError("altered second continuation")
        if (pilot.file_hash(src) != record["source"] or record["skipped_existing"] != 3
                or record["script"] != pilot.file_hash(ROOT / "outputs/pilot/continuation-1.txt")
                or data["rows"]["openai"][:3] != source["rows"]["openai"]
                or data["rows"]["anthropic"] != source["rows"]["anthropic"]
                or any(data[k] != source[k] for k in ("time", "code", "clock", "profiles", "rates_per_million"))):
            raise ValueError("altered continuation")
    for name, rows in data["rows"].items():
        (original,) = [s for s in data["summary"] if s["candidate"] == name]
        if tuple(data["rates_per_million"][name]) != pilot.RATES[name]:
            raise ValueError("tariff changed")
        meter = pilot.Meter(name, None, live=True, max_calls=data["max_calls"],
                            budget=Decimal(data["budget_per_provider"]))
        meter.stop = original["stopped"]
        meter.calls = [call for row in rows for turn in row["turns"] for call in turn["calls"]]
        unknown = 0
        for call in meter.calls:
            if (call["status"] == "transport_or_format_error" and call["usd"] is None
                    and call["resolved_model"] is None and all(call.get(k) is None for k in COUNTS)):
                unknown += 1
                continue
            cost = price(name, call)
            if cost is None or cost != Decimal(call["usd"]) or call["resolved_model"] != meter.model:
                raise ValueError("unverified charge or model")
            meter.spent += cost
        if (not meter.calls or len(meter.calls) != original["calls"]
                or meter.spent != Decimal(original["known_subtotal_usd"])
                or (original["total_usd"] is None) != bool(unknown)
                or (not unknown and meter.spent != Decimal(original["total_usd"]))):
            raise ValueError("incomplete billing ledger")
        result = pilot.summarize(rows, meter, cases, original["repeats"])
        for key in ("model", "turns", "issues", "passed", "passed_by_profile", "second_reads", "dialogue_metrics",
                    "p50_api_ms", "p95_api_ms", "p50_turn_ms", "p95_turn_ms"):
            if original[key] != result[key]:
                raise ValueError("inconsistent recorded result")
        counts = {key: sum(c[key] for c in meter.calls if c["usd"] is not None) for key in COUNTS}
        # A projection only. Early handoffs, unlike successful conversations, can truncate the sample.
        priced_turns = [t for row in rows for t in row["turns"] if t["calls"]
                        and all(c["usd"] is not None for c in t["calls"])]
        priced_sum = sum(Decimal(c["usd"]) for t in priced_turns for c in t["calls"])
        estimate = (str(round(priced_sum * 180 * 41 / 12 / len(priced_turns), 6))
                    if priced_turns and len(rows) == len(cases) and not meter.stop else None)
        results[name] = dict(model=meter.model, tokens=counts, summary=result, unknown_calls=unknown,
                             metered_turns=len(priced_turns), projected_180_usd=estimate)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--against", type=Path, help="Earlier live report with the same plan")
    args = parser.parse_args()
    data = json.loads(args.report.read_bytes())
    output = dict(source=pilot.file_hash(args.report), analysis_code=pilot.code_hash(), results=audit(data))
    if args.against:
        earlier = json.loads(args.against.read_bytes())
        output.update(earlier_source=pilot.file_hash(args.against), earlier_results=audit(earlier),
                      paired=compare(earlier, data))
    print(json.dumps(output, indent=2))

