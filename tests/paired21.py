"""Offline trial20 comparison of the locked 0.20 and 0.21 revisions. Print only aggregates."""
import argparse
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audit20 import audit, require
from variant21 import TARGET as FINAL21
from axon.core.common import digest
from tools import model_pilot as pilot


FINAL20 = "5251ae95b2b0c91e425e4cbe85c94f7ea817eb2d34fb2328bd3d2b6571096138"
CANDIDATE21 = "8e73978b288e666d40edeb2a9598af5b4fbf11e8052dc84be0f93fa53c69779f"
SIDES = ("baseline", "candidate")
OUTCOME = {(True, True): "both", (False, False): "neither",
           (True, False): "baseline_only", (False, True): "candidate_only"}


def check_transitions(row, case):
    """Cross-check field opportunities and aggregate failures against the mismatch sets.

    Actual field values are intentionally absent. The split between missed and
    incorrect corrections (or dropped and overwritten values) is not recoverable.
    """
    prior = {}
    for turn, target in zip(row["turns"], case["turns"]):
        facts, errors, counts = target["facts"], set(turn["mismatch"]), turn["diagnostics"]
        corrections = {k for k in facts.keys() & prior.keys() if digest(facts[k]) != digest(prior[k])}
        additions = facts.keys() - prior.keys()
        removals = prior.keys() - facts.keys()
        expected = dict(diagnosed_turns=1, corrections=len(corrections),
                        required_additions=len(additions), new_field_error=len(additions & errors),
                        required_removals=len(removals), uncleared=len(removals & errors))
        require(all(type(v) is int and v >= 0 for v in counts.values())
                and all(counts.get(k, 0) == n for k, n in expected.items())
                and counts.get("missed_correction", 0) + counts.get("wrong_correction", 0)
                == len(corrections & errors)
                and counts.get("dropped", 0) + counts.get("overwritten", 0)
                == counts.get("context_loss", 0), "inconsistent field diagnostics")
        prior = facts


def question_counts(turns, targets):
    """Count actual sends within a single dialogue. Deferrals never enter history."""
    seen, stats = set(), Counter()
    for turn, target in zip(turns, targets):
        stats["turns"] += 1
        stats["deferred"] += bool(turn.get("deferred_question"))
        question = turn.get("asked")
        if question:
            stats["questions"] += 1
            if question in seen:
                stats["repeats"] += 1
                stats["repeat_with_unasked_alternative"] += bool(set(target["ask"]) - seen)
            seen.add(question)
    return stats


def paired(before, after, cases, repeats):
    """Align by planned dialogue and repetition, cutting at the first error on either side."""
    groups = [{(r["id"], r["repeat"]): r for r in rows} for rows in (before, after)]
    require(all(len(g) == len(rows) for g, rows in zip(groups, (before, after))), "duplicate row")
    outcomes = Counter()
    prefix = {side: Counter() for side in SIDES}
    passed = {side: Counter() for side in SIDES}
    for case in cases:
        for n in range(1, repeats + 1):
            pair = [group.get((case["id"], n)) for group in groups]
            if None in pair:
                outcomes["unpaired"] += 1
                continue
            left, right = pair
            outcomes[OUTCOME[left["passed"], right["passed"]]] += 1
            length = 0
            for old, new in zip(left["turns"], right["turns"]):
                if old["errors"] or new["errors"]:
                    break
                length += 1
            for side, row in zip(SIDES, pair):
                counts = question_counts(row["turns"][:length], case["turns"])
                prefix[side].update(counts)
                if left["passed"] and right["passed"]:
                    passed[side].update(counts)

    def counts(groups):
        keys = ("turns", "questions", "repeats", "repeat_with_unasked_alternative", "deferred")
        return {side: {key: group[key] for key in keys} for side, group in groups.items()}

    labels = (*OUTCOME.values(), "unpaired")
    return dict(outcomes={k: outcomes[k] for k in labels},
                common_clean_prefix=counts(prefix), both_passed=counts(passed))


def observed(result, rows, cases):
    """Descriptive totals for all attempts, including API failures and early stops."""
    by_id = {c["id"]: c for c in cases}
    for row in rows:
        check_transitions(row, by_id[row["id"]])
    turns = [t for r in rows for t in r["turns"]]
    calls = [c for t in turns for c in t["calls"]]
    stats = result["overall"].copy()
    diagnostics = Counter()
    for turn in turns:
        diagnostics.update(turn["diagnostics"])
    for key in ("dropped", "overwritten", "required_removals", "uncleared",
                "required_additions", "new_field_error", "persisting_field_errors"):
        stats[key] = diagnostics[key]
    stats["passed_auto"] = stats["passed"] - stats["passed_handoff"]
    stats["passed_without_deferral"] = sum(
        r["passed"] and not any(t.get("deferred_question") for t in r["turns"]) for r in rows)
    aligned = [(t, target) for r in rows for t, target in zip(r["turns"], by_id[r["id"]]["turns"])]
    stats["missing_question"] = sum(bool(target["ask"]) and not t["asked"] and not t.get("deferred_question")
                                    for t, target in aligned)
    stats["expected_auto_turns"] = sum(target["mode"] == "auto" for _, target in aligned)
    stats["missed_handoff"] = sum(target["mode"] == "waiting" and t["mode"] == "auto"
                                  for t, target in aligned)
    stats["api_status"] = dict(Counter(c["status"] for c in calls))
    failed = [(t, target) for t, target in aligned if any(c["status"] != "ok" for c in t["calls"])]
    stats["api_error_turns"] = len(failed)
    stats["unexpected_handoff_with_api_error"] = sum(target["mode"] == "auto" and t["mode"] == "waiting"
                                                     for t, target in failed)
    stats["model_error_turns"] = sum("model_error" in t["errors"] for t in turns)
    stats["no_call_turns"] = sum(not t["calls"] for t in turns)
    stats["stopped"], stats["complete"] = result["stopped"], result["complete"]
    stats["usd_per_success"] = (str(round(Decimal(stats["total_usd"]) / stats["passed"], 8))
                                if stats["complete"] and stats["passed"] and stats["total_usd"] else None)
    for unit, entries in (("turn", turns), ("api", calls)):
        for p in (50, 95):
            stats[f"p{p}_{unit}_ms"] = pilot.percentile([x["ms"] for x in entries], p / 100)
    return stats


def compare(baseline, candidate, *, final=False):
    """Audit both original artifacts. Do not stitch retries or replace failed attempts."""
    raw = [path.read_bytes() for path in (baseline, candidate)]
    data = [json.loads(content) for content in raw]
    before, after = data
    audits = [audit(run) for run in data]
    cases, inputs = pilot.read_suite("trial20")
    repeats = audits[0]["repeats"]
    times = [datetime.fromisoformat(run["time"]) for run in data]
    require(before["code"] == FINAL20 and after["code"] == (FINAL21 if final else CANDIDATE21)
            and all(t.tzinfo for t in times) and times[0] < times[1], "invalid revision order")
    require(repeats == audits[1]["repeats"] and all(run[k] == v for run in data for k, v in inputs.items())
            and before["postgres"] == after["postgres"] and before["max_calls"] == after["max_calls"]
            and Decimal(before["budget_per_provider"]) == Decimal("0.10")
            and Decimal(after["budget_per_provider"]) == Decimal("0.085" if final else "0.10"),
            "different experiment conditions")
    sources = {side: dict(sha256=sha256(content).hexdigest(), code=run["code"], time=t.isoformat(),
                          budget_per_provider=run["budget_per_provider"], max_calls=run["max_calls"])
               for side, content, run, t in zip(SIDES, raw, data, times)}
    results = {}
    for name in pilot.PANELS["core"]:
        groups = [run["rows"][name] for run in data]
        stats = {side: observed(report["results"][name], rows, cases)
                 for side, report, rows in zip(SIDES, audits, groups)}
        results[name] = dict(model=pilot.RATES[name][0], **stats,
                             paired=paired(*groups, cases, repeats))
    return dict(suite="trial20", repeats=repeats, sources=sources, results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--final", action="store_true")
    args = parser.parse_args()
    try:
        output = compare(args.baseline, args.candidate, final=args.final)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, InvalidOperation):
        parser.error("Invalid or incompatible trial20 reports")
    print(json.dumps(output, indent=2))
