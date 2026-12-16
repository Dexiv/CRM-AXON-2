"""Offline comparison of trial20 against 0.21 B, retaining interrupted attempts."""
import argparse
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
elif __package__:
    # Legacy audit20 and paired21 import their siblings by module name.
    sys.path.insert(0, str(ROOT / "tests"))

from audit20 import audit, check_rows, require, section
from paired21 import FINAL21, observed, paired, pilot
from tools.pilot_meter import COUNTS, price


ORIGINAL = ROOT / "outputs/pilot/live-0b0a19623227.json"
TAIL = ORIGINAL.with_name("supplement21-0b0a19623227.json")
# LF-normalized fingerprints, as used by the original supplement runner.
ORIGINAL_HASH = "e9fc02a6ecf2019e71a082007908bea2c776ae959d2bacae0be37865ae717b29"
TAIL_HASH = "c729c8c6e8fb09a20c132ccef8d2f1df2d8cf2385268d099436bd68247d9ba10"
LIMIT = Decimal("0.085")
SUPPLEMENT_LIMIT = Decimal("0.030")
SUPPLEMENT_SCRIPT = Path(__file__).with_name("supplement22.py")
PANEL = ("openai", "anthropic")


def unique(items):
    obj = dict(items)
    require(len(obj) == len(items), "duplicate JSON key")
    return obj


def reserve(name, size):
    require(type(size) is int and 0 < size <= pilot.openai_provider._MAX_REQUEST, "bad request size")
    upper = size + 8192
    return price(name, dict(input_tokens=upper, output_tokens=1024,
                            cache_write_tokens=upper, cache_read_tokens=0))


def phase(call):
    return "verification" if call["verification"] else "primary"


def verify_calls(name, turns, stop, budget, max_calls, *, allowance=2):
    """Replay pre-call admission with timeout reservations separate from measured charges."""
    balance = Decimal(0)
    timeouts = 0
    cause = None
    count = sum(len(t["calls"]) for t in turns)
    require(turns and count <= max_calls, "invalid coverage or call count")
    for turn in turns:
        calls = turn["calls"]
        require(not cause and len(calls) <= 3 and (not calls or not calls[0]["verification"])
                and sum(c["ms"] for c in calls) <= turn["ms"] + 1, "invalid call sequence")
        trace = [(check["phase"], check["code"]) for check in turn.get("checks", [])
                 if check["code"] in ("timeout", "output_limit")]
        require(trace == [(phase(c), c["failure_code"]) for c in calls if c.get("failure_code")],
                "API failure does not match CRM trace")
        for i, c in enumerate(calls):
            status, reason = c["status"], c.get("stop_reason")
            failure = c.get("failure_code")
            truncation = (reason == "max_tokens" if name == "anthropic"
                          else reason == "max_output_tokens" and c.get("provider_status") == "incomplete")
            timeout = "timeout_reserve_usd" in c
            require(not cause and (not i or not calls[i - 1]["verification"] or c["verification"])
                    and (status == "ok" or i == len(calls) - 1 and turn["errors"])
                    and (status != "ok" or (not reason and not c.get("provider_status")))
                    and (status == "output_limit") == truncation
                    and (failure is None or failure == "timeout" and status == "transport_or_format_error"
                         or failure == "output_limit" and truncation), "inconsistent API status")
            require(all(c[k] is None or type(c[k]) is int and 0 <= c[k] < 2**31 for k in COUNTS)
                    and (c["output_tokens"] or 0) <= 1024
                    and (status not in ("ok", "output_limit") or c["resolved_model"] == pilot.RATES[name][0]),
                    "invalid usage or model")
            pending = reserve(name, c["bytes"])
            require(balance + pending <= budget, "call over budget")
            if timeout:
                require(timeouts < allowance and c["timeout_reserve_usd"] and c["resolved_model"] is None
                        and all(c[k] is None for k in COUNTS), "invalid timeout")
                timeouts += 1
                balance += pending
            elif c["usd"] is not None:
                balance += Decimal(c["usd"])
            if status == "transport_or_format_error" and not timeout:
                require(failure != "timeout" or timeouts == allowance, "missing timeout reservation")
                cause = "provider_error"
            elif status in ("model_unknown", "model_mismatch"):
                require(c["resolved_model"] is None, "unexpected model identity")
                cause = status
            elif c["usd"] is None and not timeout:
                cause = "usage_unknown"
            elif balance >= budget and not timeout:
                cause = "budget"
        require(("output_limit" in turn["errors"]) == any(c["status"] == "output_limit" for c in calls)
                and ("no_inference" in turn["errors"]) == (not calls), "inconsistent turn status")
        if "unexpected_side_effect" in turn["errors"]:
            cause = "side_effect"
    # Rejected requests have no recorded byte size. Only a necessary bound is observable.
    if stop in ("budget_reserve", "configuration_changed", "call_limit"):
        require(not cause and turns[-1]["errors"] and len(turns[-1]["calls"]) < 3, "missing rejected request")
        if stop == "budget_reserve":
            require(balance + reserve(name, pilot.openai_provider._MAX_REQUEST) > budget, "impossible reserve stop")
        if stop == "call_limit":
            require(count == max_calls, "incorrect call limit stop")
        cause = stop
    require(cause == stop, "unsupported stop")


def verify_grades(row, case):
    """Rebuild observable grades. Mismatch keys cannot tell missing and wrong values apart."""
    previous, prior = {}, {}
    for t, target in zip(row["turns"], case["turns"]):
        require(type(t["step"]) is int and type(row["repeat"]) is int
                and t["mismatch"] == sorted(set(t["mismatch"])), "invalid step or fields")
        fields = {**target["facts"], **dict.fromkeys(t["mismatch"], "__mismatch__")}
        actual = dict(t, fields=fields)
        expected = pilot.grades(target, actual, previous, prior)
        # These checks depend on details omitted from the privacy-preserving transcript.
        extra = {"visible_reply", "invalid_deferral", "unexpected_side_effect", "no_inference", "output_limit"}
        if target.get("quote_kgs"):
            extra.add("offer_terms")
        require([e for e in t["errors"] if e not in extra] == expected
                and len(set(t["errors"])) == len(t["errors"]), "inconsistent turn grade")
        ambiguous = {"missed_correction", "wrong_correction", "dropped", "overwritten"}
        computed = pilot.dialogue_metrics.diagnose(target, actual, previous, prior)
        require({k: v for k, v in computed.items() if k not in ambiguous}
                == {k: v for k, v in t["diagnostics"].items() if k not in ambiguous},
                "inconsistent diagnostics")
        previous, prior = fields, target["facts"]


def inspect(path, expected_code, cases, inputs):
    raw = path.read_bytes()
    data = json.loads(raw, object_pairs_hook=unique)
    require(data["code"] == expected_code and pilot.PANELS["core"] == PANEL
            and data["budget_per_provider"] == str(LIMIT) and data["max_calls"] == 204
            and all(data[k] == v for k, v in inputs.items()), "different trial")
    result = audit(data)
    require(result["repeats"] == 1, "wrong repeat count")
    for name, group in result["results"].items():
        rows = data["rows"][name]
        require(rows, "missing provider")
        for row, case in zip(rows, cases):
            verify_grades(row, case)
        verify_calls(name, [t for row in rows for t in row["turns"]], group["stopped"], LIMIT, 204)
    source = dict(sha256=sha256(raw).hexdigest(), code=expected_code, time=data["time"],
                  budget_per_provider=str(LIMIT), max_calls=204)
    return data, result["results"], source


def metrics(group, rows, cases):
    stats = observed(group, rows, cases)
    turns = [t for r in rows for t in r["turns"]]
    stats["failure_codes"] = dict(Counter(c["failure_code"] for t in turns for c in t["calls"]
                                          if c.get("failure_code")))
    stats["api_errors_by_phase"] = dict(Counter(phase(c) for t in turns for c in t["calls"]
                                                if c["status"] != "ok"))
    stats["api_ok_turns"] = sum(bool(t["calls"]) and all(c["status"] == "ok" for c in t["calls"])
                                for t in turns)
    stats["covered_plan"] = len(rows) == len(cases)
    return stats


def continuation(path, source, parent, results, cases, *, baseline=False, last=False):
    """Validate each independent suffix, including its own call and timeout limits."""
    raw = path.read_bytes()
    data = json.loads(raw, object_pairs_hook=unique)
    summary, extra = data["summary"], data["rows"]
    name, stop = summary["candidate"], summary["stopped"]
    require(name in PANEL and results[name]["stopped"] == "provider_error" and extra,
            "no interrupted provider")
    remaining = cases[len(parent["rows"][name]):]
    if baseline:
        require(name == "openai" and len(remaining) == len(extra) == 5, "unexpected baseline supplement")
        script, cap, budget = Path(__file__).with_name("supplement21.py"), 54, Decimal("0.020")
    elif last:
        require(name == "openai" and len(remaining) == len(extra) == 1 and
                pilot.file_hash(source) == "d20cb2bf4ad8786c922f7fe82dfbee17e3c6f6f2882f709b504d476c3fa502e5",
                "ineligible final scenario")
        script = Path(__file__).with_name("last22.py")
        cap, budget = 3 * len(remaining[0]["turns"]), Decimal("0.008")
    else:
        require(0 < len(remaining) <= 10, "ineligible supplement")
        script, cap, budget = SUPPLEMENT_SCRIPT, 3 * sum(len(c["turns"]) for c in remaining), SUPPLEMENT_LIMIT
    stamp = datetime.fromisoformat(data["time"])
    require(data["source"] == pilot.file_hash(source) and data["script"] == pilot.file_hash(script)
            and all(data[k] == parent[k] for k in ("code", "profiles", "postgres"))
            and stamp.tzinfo and stamp > datetime.fromisoformat(parent["time"])
            and type(data["max_calls"]) is int and data["max_calls"] == cap
            and data["budget"] == str(budget), "different continuation conditions")
    check_rows(extra, remaining, 1, stop)
    for row, case in zip(extra, remaining):
        verify_grades(row, case)
    turns = [t for row in extra for t in row["turns"]]
    verify_calls(name, turns, stop, budget, cap)
    overall = section(name, extra, remaining, 1)
    meter = pilot.Meter(name, None, live=True, max_calls=cap, budget=budget)
    meter.calls = [c for t in turns for c in t["calls"]]
    meter.spent = Decimal(overall["known_subtotal_usd"])
    meter.stop = stop
    require(pilot.digest(summary) == pilot.digest(pilot.summarize(extra, meter, remaining, 1)),
            "incorrect supplement summary")
    meta = dict(sha256=sha256(raw).hexdigest(), time=data["time"], code=data["code"], script=data["script"],
                source=data["source"], provider=name, max_calls=cap, budget=str(budget), stopped=stop,
                attempted=len(extra), passed=overall["passed"], calls=overall["calls"],
                known_subtotal_usd=overall["known_subtotal_usd"], unknown_calls=overall["unknown_calls"])
    return meta, extra


def extend(name, rows, extra, cases, original):
    combined = rows + extra
    group = dict(overall=section(name, combined, cases, 1), complete=False, stopped=original["stopped"])
    return combined, dict(metrics(group, combined, cases), before_supplement=original)


def run(path, expected_code, supplement=None):
    cases, inputs = pilot.read_suite("trial20")
    require(pilot.file_hash(ORIGINAL) == ORIGINAL_HASH and pilot.file_hash(TAIL) == TAIL_HASH
            and expected_code != FINAL21, "unrecognized versions")
    before, initial, baseline = inspect(ORIGINAL, FINAL21, cases, inputs)
    after, current, candidate = inspect(path, expected_code, cases, inputs)
    tail, extra = continuation(TAIL, ORIGINAL, before, initial, cases, baseline=True)
    sources = dict(baseline=baseline, supplement=tail, candidate=candidate)
    times = [datetime.fromisoformat(s["time"]) for s in sources.values()]
    require(all(t.tzinfo for t in times) and times[0] < times[1] < times[2]
            and before["postgres"] == after["postgres"], "incompatible runs")
    suffixes, files = {}, {}
    if supplement is not None:
        for item in supplement if isinstance(supplement, (list, tuple)) else [supplement]:
            name = json.loads(item.read_bytes(), object_pairs_hook=unique)["summary"]["candidate"]
            if name in files:
                prev = sources[f"candidate_supplement_{name}"]
                require(prev["stopped"] == "provider_error" and f"candidate_last_{name}" not in sources,
                        "invalid attempt to resume")
                joined = dict(after, time=prev["time"], rows=after["rows"] | {
                    name: after["rows"][name] + suffixes[name]})
                meta, group = continuation(item, files[name], joined, current, cases, last=True)
                require(meta["provider"] == name, "different provider")
                suffixes[name] = suffixes[name] + group
                sources[f"candidate_last_{name}"] = meta
                continue
            meta, group = continuation(item, path, after, current, cases)
            name = meta["provider"]
            require(name not in suffixes, "repeated supplement")
            files[name] = item
            suffixes[name] = group
            sources[f"candidate_supplement_{name}"] = meta
    results = {}
    for name in PANEL:
        left, right = before["rows"][name], after["rows"][name]
        old = metrics(initial[name], left, cases)
        new = metrics(current[name], right, cases)
        if name == "openai":
            left, old = extend(name, left, extra, cases, old)
        if name in suffixes:
            right, new = extend(name, right, suffixes[name], cases, new)
        results[name] = dict(model=pilot.RATES[name][0], baseline=old, candidate=new,
                             paired=paired(left, right, cases, 1))
    stats = [result["candidate"] for result in results.values()]
    total = sum(Decimal(s["known_subtotal_usd"]) for s in stats)
    billing = dict(calls=sum(s["calls"] for s in stats), known_subtotal_usd=str(total),
                   unknown_calls=sum(s["unknown_calls"] for s in stats),
                   total_usd=str(total) if all(s["total_usd"] for s in stats) else None)
    return dict(**inputs, profiles=after["profiles"], clock=after["clock"], postgres=after["postgres"],
                repeats=1, sources=sources, results=results, billing=billing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("expected_code")
    parser.add_argument("--supplement", type=Path, action="append")
    args = parser.parse_args()
    try:
        output = run(args.report, args.expected_code, args.supplement)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, InvalidOperation):
        parser.error("Invalid or incompatible trial20 reports")
    print(json.dumps(output, indent=2))
