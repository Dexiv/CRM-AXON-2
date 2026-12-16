"""Offline audit of a trial20 transcript. Never print customer text, prompts or responses."""
import argparse
from collections import Counter
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from tools import model_pilot as pilot
from axon.core.instructions import public_field
from tools.pilot_meter import COUNTS, Meter, price


def require(ok, message):
    if not ok:
        raise ValueError(message)


def ledger(name, calls):
    """Reprice from recorded token counts. A missing charge cannot be treated as zero."""
    total, unknown = Decimal(0), 0
    reserved, timeouts = Decimal(0), 0
    model = pilot.RATES[name][0]
    tokens = Counter()
    for c in calls:
        require(c["status"] in {"ok", "output_limit", "transport_or_format_error",
                                "model_unknown", "model_mismatch"}
                and type(c["verification"]) is bool and type(c["ms"]) is int and c["ms"] >= 0,
                "invalid API record")
        require(c["resolved_model"] in (None, model), "model mismatch")
        amount = price(name, c) if c["resolved_model"] == model else None
        if c.get("timeout_reserve_usd") is not None:
            require(amount is None and c["status"] == "transport_or_format_error"
                    and type(c["bytes"]) is int and c["bytes"] > 0, "invalid timeout record")
            upper = c["bytes"] + 8192
            reserve = price(name, dict(input_tokens=upper, output_tokens=1024,
                                       cache_write_tokens=upper, cache_read_tokens=0))
            require(reserve is not None and Decimal(c["timeout_reserve_usd"]) == reserve,
                    "incorrect timeout reserve")
            reserved += reserve
            timeouts += 1
        if amount is None:
            require(c["usd"] is None, "unverifiable charge")
            unknown += 1
        else:
            require(isinstance(c["usd"], str) and Decimal(c["usd"]) == amount, "charge mismatch")
            total += amount
            tokens.update({key: c[key] for key in COUNTS})
    return dict(calls=len(calls), second_reads=sum(c["verification"] for c in calls),
                reserved_timeouts=timeouts, timeout_reserve_usd=str(reserved),
                metered_tokens={k: tokens[k] for k in COUNTS}, unknown_calls=unknown,
                known_subtotal_usd=str(total), total_usd=None if unknown or not calls else str(total))


@lru_cache
def eligible(profile):
    require(profile in {"hotel", "sport"}, "unknown profile")
    config = json.loads((ROOT / "architecture/profiles" / (profile + ".json")).read_bytes())
    return {f["id"] for f in config["fields"] if f["type"] not in {"date", "datetime"}
            and public_field(f, config.get("private", ()))}


def check_rows(rows, cases, repeats, stop, *, allow_verified_hold=False):
    plan = [(case, n) for n in range(1, repeats + 1) for case in cases]
    require(len(rows) <= len(plan) and (len(rows) == len(plan) or stop), "incomplete plan without stop")
    for i, (row, (case, n)) in enumerate(zip(rows, plan)):
        require((row["id"], row["profile"], row["repeat"]) == (case["id"], case["profile"], n),
                "wrong case, order or repeat")
        turns = row["turns"]
        size = len(case["turns"])
        require(0 < len(turns) <= size, "bad dialogue length")
        before, previous_errors = {}, set()
        for j, (turn, target) in enumerate(zip(turns, case["turns"]), 1):
            require(turn["step"] == j and type(turn["ms"]) is int and turn["ms"] >= 0
                    and isinstance(turn["errors"], list) and turn["mode"] in ("waiting", "auto")
                    and (j == len(turns) or turn["mode"] == "auto"), "invalid turn")
            ask, deferred = turn.get("asked"), turn.get("deferred_question")
            require(not (ask and deferred), "question both sent and deferred")
            facts = target["facts"]
            if deferred:
                require(deferred in eligible(case["profile"]) and deferred not in facts
                        and j > 1 and turns[j - 2]["asked"] == deferred
                        and (target["ask"] == [deferred] or
                             (allow_verified_hold and turn.get("kept_after_supplement") is True
                              and turn.get("verified_supplement") is True and deferred in target["ask"]))
                        and before.keys() < facts.keys() and all(facts[k] == v for k, v in before.items()),
                        "invalid deferred question")
            retained = {k for k in (facts.keys() & before.keys()) - previous_errors if facts[k] == before[k]}
            mismatch = set(turn["mismatch"])
            diag = turn["diagnostics"]
            require(diag.get("retainable_fields", 0) == len(retained)
                    and diag.get("context_loss", 0) == len(retained & mismatch)
                    and diag.get("questions", 0) == int(bool(ask))
                    and diag.get("deferred_question", 0) == int(bool(deferred)), "diagnostic mismatch")
            before, previous_errors = facts, mismatch
            if not turn["errors"]:
                require(turn["calls"] and all(c["status"] == "ok" for c in turn["calls"])
                        and not turn["mismatch"] and turn["mode"] == target["mode"]
                        and turn["stage"] == target["stage"] and turn["quote_kgs"] == target.get("quote_kgs")
                        and (ask or deferred) in (target["ask"] or [None])
                        and (turn["mode"] != "waiting" or turn["reason"] == target["handoff_reason"]),
                        "ungraded turn mismatch")
        complete = len(turns) == size
        terminal = turns[-1]
        finished = complete or terminal["mode"] == "waiting"
        if not finished:
            require((i == len(rows) - 1 and stop) or "output_limit" in terminal["errors"],
                    "unexpected truncation")
        require(row["finished"] is finished and row["passed"] is (complete and not any(t["errors"] for t in turns)),
                "incorrect scenario result")


def section(name, rows, cases, repeats):
    by_id = {c["id"]: c for c in cases}
    group = [r for r in rows if r["id"] in by_id]
    calls = [c for r in group for t in r["turns"] for c in t["calls"]]
    planned = repeats * len(cases)
    planned_turns = repeats * sum(len(c["turns"]) for c in cases)
    observed = sum(len(r["turns"]) for r in group)
    stats, passed, language, profile = Counter(), Counter(), Counter(), Counter()
    for row in group:
        case = by_id[row["id"]]
        seen = set()
        for t, target in zip(row["turns"], case["turns"]):
            question = t.get("asked")
            stats["deferred"] += bool(t.get("deferred_question"))
            if question:
                stats["questions"] += 1
                stats["asked_known"] += question in target["facts"]
                stats["extra_question"] += question not in target["ask"]
                if question in seen:
                    stats["repeated_question"] += 1
                    stats["repeat_with_unasked_alternative"] += bool(set(target["ask"]) - seen)
                seen.add(question)
            stats["unexpected_handoff"] += t["mode"] == "waiting" and target["mode"] == "auto"
            stats["error_turns"] += bool(t["errors"])
            for key in ("context_loss", "retainable_fields", "missed_correction", "wrong_correction", "corrections"):
                stats[key] += t.get("diagnostics", {}).get(key, 0)
        if row["passed"]:
            passed[row["id"]] += 1
            language[case["language"]] += 1
            profile[case["profile"]] += 1
            stats["passed_handoff"] += row["turns"][-1]["mode"] == "waiting"
            stats["passed_quote"] += any(t["quote_kgs"] is not None for t in row["turns"])

    def breakdown(field, successes):
        return {label: {"planned": repeats * count, "passed": successes[label]}
                for label, count in Counter(c[field] for c in cases).items()}

    keys = ("questions deferred repeated_question repeat_with_unasked_alternative extra_question asked_known "
            "unexpected_handoff error_turns passed_handoff passed_quote context_loss retainable_fields "
            "missed_correction wrong_correction corrections").split()
    return dict(planned=planned, attempted=len(group), passed=sum(passed.values()),
                finished=sum(r["finished"] for r in group), planned_turns=planned_turns,
                observed_turns=observed, skipped_turns=planned_turns - observed,
                passed_every_repeat=(sum(v == repeats for v in passed.values())
                                     if repeats > 1 and observed == planned_turns else None),
                by_language=breakdown("language", language), by_profile=breakdown("profile", profile),
                **{k: stats[k] for k in keys}, **ledger(name, calls))


def audit(data):
    require(data["suite"] in ("trial20", "check20"), "unexpected suite")
    control = data["suite"] == "check20"
    cases, meta = pilot.read_suite(data["suite"])
    split = 2 if control else 8
    pair = pilot.PANELS["core"]
    require(data["mode"] == "live" and data["smoke"] is False and len(cases) == (4 if control else 20)
            and data["profiles"] == pilot.APPROVED_PROFILES and data["clock"] == pilot.START.isoformat()
            and all(data[k] == meta[k] for k in ("suite", "blind_banks", "fresh_banks"))
            and re.fullmatch("[0-9a-f]{64}", data["code"]), "wrong experiment")
    require(set(data["rows"]) == set(pair) and len(data["summary"]) == len(pair)
            and {s["candidate"] for s in data["summary"]} == set(pair), "wrong panel")
    repeats = data["summary"][0]["repeats"]
    require(type(repeats) is int and repeats in (1, 2, 3), "invalid repeat count")
    results = {}
    for original in data["summary"]:
        name, stop = original["candidate"], original["stopped"]
        require(stop in (None, "budget", "call_limit", "budget_reserve", "configuration_changed",
                         "side_effect", "provider_error", "model_unknown", "model_mismatch", "usage_unknown"),
                "unrecognized stop")
        require(tuple(data["rates_per_million"][name]) == pilot.RATES[name], "unrecognized rates")
        rows = data["rows"][name]
        check_rows(rows, cases, repeats, stop)
        overall = section(name, rows, cases, repeats)
        meter = Meter(name, None, live=True, max_calls=data["max_calls"], budget=Decimal(data["budget_per_provider"]))
        meter.stop = stop
        meter.calls = [c for row in rows for t in row["turns"] for c in t["calls"]]
        meter.spent = Decimal(overall["known_subtotal_usd"])
        require(type(meter.max_calls) is int and 1 <= meter.max_calls <= 500
                and len(meter.calls) <= meter.max_calls and meter.budget.is_finite() and 0 < meter.budget <= 5,
                "limits")
        if stop:
            overall["passed_every_repeat"] = None
        if stop == "call_limit":
            require(len(meter.calls) == meter.max_calls, "inconsistent call limit")
        if stop == "provider_error":
            require(meter.calls and meter.calls[-1]["status"] == "transport_or_format_error"
                    and "timeout_reserve_usd" not in meter.calls[-1], "inconsistent provider error")
        require(overall["reserved_timeouts"] <= 2, "timeout allowance exceeded")
        for i, call in enumerate(meter.calls):
            if call["status"] in ("transport_or_format_error", "model_unknown", "model_mismatch") or call["usd"] is None:
                require(call.get("timeout_reserve_usd") or (stop and i == len(meter.calls) - 1),
                        "unreserved failed call without stop")
        require(pilot.summarize(rows, meter, cases, repeats) == original, "summary mismatch")
        require(overall["passed_every_repeat"] == original["passed_every_repeat"], "repeat score mismatch")
        results[name] = dict(model=meter.model, stopped=stop, complete=original["complete"], overall=overall,
                             fresh20=section(name, rows, cases[:split], repeats),
                             blind19=section(name, rows, cases[split:], repeats))
    return dict(code=data["code"], repeats=repeats, results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    raw = parser.parse_args().report.read_bytes()
    try:
        output = audit(json.loads(raw))
    except (ValueError, KeyError, TypeError, IndexError, InvalidOperation):
        parser.error("Invalid trial20 transcript or inconsistent accounting")
    print(json.dumps(dict(source_sha256=sha256(raw).hexdigest(), **output), indent=2))
