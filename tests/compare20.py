"""Paired regression analysis on the unchanged 0.19 inputs. No language or domain rules."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import argparse
import json
from pathlib import Path

from audit20 import audit, check_rows, ledger, require, section, ROOT
from tools import model_pilot as pilot


REFERENCE = ROOT / "outputs/pilot/finished-2e508fb14058.json"
BASE_SHA = "759d2a17a02b7a97125b9172710958aa6e395510a46a18d7dcf71267ea4f25c4"


def paired(before, after, ids):
    """Failures at a shorter horizon cannot be credited as questions saved."""
    rows = {}
    for name, group in (("before", before), ("after", after)):
        cases = {r["id"]: r for r in group if r["id"] in ids}
        require(len(cases) == sum(r["id"] in ids for r in group), "duplicate comparison row")
        rows[name] = cases
    totals = Counter()
    outcomes = {key: [] for key in ("both", "before_only", "after_only", "neither", "not_attempted")}
    for key in sorted(ids):
        if not all(key in cases for cases in rows.values()):
            outcomes["not_attempted"].append(key)
            continue
        left, right = rows["before"][key], rows["after"][key]
        success = left["passed"], right["passed"]
        label = {(True, True): "both", (True, False): "before_only",
                 (False, True): "after_only", (False, False): "neither"}[success]
        outcomes[label].append(key)
        if right["passed"] and not any(t.get("deferred_question") for t in right["turns"]):
            totals["passed_without_deferral"] += 1
        history = (set(), set())
        for old, new in zip(left["turns"], right["turns"]):
            # End the comparison on the first divergence from the target.
            # Only correctly processed common prefixes can show a safe reduction.
            if old["errors"] or new["errors"]:
                break
            totals["matched_clean_turns"] += 1
            for side, turn, seen in zip(("before", "after"), (old, new), history, strict=True):
                q = turn.get("asked")
                if q:
                    totals[side + "_questions"] += 1
                    totals[side + "_repeats"] += int(q in seen)
                    seen.add(q)
            if new.get("deferred_question"):
                totals["deferrals"] += 1
                totals["replaced_same_question"] += int(old.get("asked") == new["deferred_question"])
    return dict(outcomes=outcomes, **{name: totals[name] for name in (
        "passed_without_deferral", "matched_clean_turns", "before_questions", "after_questions",
        "before_repeats", "after_repeats", "deferrals", "replaced_same_question")})


def extend(current, report, path):
    """Validate a separate run, without replaying, omitting or replacing an earlier attempt."""
    data = json.loads(path.read_bytes())
    initial = current["rows"]["openai"]
    cases = pilot.read_suite("trial20")[0]
    require(len(initial) == 16 and report["results"]["openai"]["stopped"] == "provider_error"
            and all(current[k] == data[k] for k in ("code", "profiles", "postgres"))
            and data["script"] == pilot.file_hash(ROOT / "tests/supplement20.py")
            and data["source"] == report["source_lf_sha256"], "invalid supplement")
    rows = data["rows"]
    stop = data["summary"]["stopped"]
    check_rows(rows, cases[16:], 1, stop)
    meter = pilot.Meter("openai", None, live=True, max_calls=data["max_calls"], budget=Decimal(data["budget"]))
    meter.calls = [c for r in rows for t in r["turns"] for c in t["calls"]]
    meter.stop = stop
    meter.spent = Decimal(ledger("openai", meter.calls)["known_subtotal_usd"])
    require(len(meter.calls) <= meter.max_calls == 42 and meter.spent <= meter.budget == Decimal("0.02")
            and pilot.summarize(rows, meter, cases[16:], 1) == data["summary"], "unverified supplement")
    original = report["results"]["openai"]
    report["initial_openai"] = original.copy()
    report["supplement_sha256"] = sha256(path.read_bytes()).hexdigest()
    initial.extend(rows)
    original.update(stopped=stop, complete=False, overall=section("openai", initial, cases, 1),
                    blind19=section("openai", initial, cases[8:], 1))


def compare(path, supplement=None):
    raw = path.read_bytes()
    current = json.loads(raw)
    report = audit(current)
    report["source_sha256"] = sha256(raw).hexdigest()
    report["source_lf_sha256"] = pilot.file_hash(path)
    require(current["suite"] == "trial20" and report["repeats"] == 1, "expected one paired pass")
    if supplement:
        extend(current, report, supplement)
    baseline = REFERENCE.read_bytes()
    require(sha256(baseline).hexdigest() == BASE_SHA, "reference changed")
    old = json.loads(baseline)
    for key in ("profiles", "blind_banks", "clock"):
        require(current[key] == old[key], "incompatible plans")
    ids = {case["id"] for case in pilot.read_suite("blind")[0]}
    for provider, result in report["results"].items():
        result["matched19"] = paired(old["rows"][provider], current["rows"][provider], ids)
    for name, rows in current["rows"].items():
        turns = [t for r in rows for t in r["turns"]]
        latency = {}
        for unit, entries in (("turn", turns), ("api", [c for t in turns for c in t["calls"]])):
            for p in [50, 95]:
                latency[f"p{p}_{unit}_ms"] = pilot.percentile([x["ms"] for x in entries], p/100)
        report["results"][name]["latency"] = latency
    return dict(reference=BASE_SHA, **report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--supplement", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.report, args.supplement), indent=2))

