"""Offline diagnostic of the turn interpreter and intake reducer. No DB, LLM or I/O adapters."""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import inspect
import json
from pathlib import Path
import platform
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from axon.core import process
from axon.lab import assistant
from axon.lab.vocabulary import language
from tools.versions import checksum


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def identity(baseline):
    files = [ROOT / "manage.py", ROOT / "requirements.txt"]
    for package in ("architecture", "axon", "tools"):
        files.extend((ROOT / package).rglob("*.py"))
    # Keep the historical baseline intact and report the current source path.
    moved = {"axon/core/assistant.py": "axon/lab/assistant.py"}
    names = [moved.get(path, path) for path in baseline["sha256"]]
    names.extend(["tools/dialog_eval.py", "tests/dialog_eval.json", "tests/dialog_eval_baseline.json"])
    return {"python": platform.python_version(), "code": checksum(files),
            "sha256": {n: sha256((ROOT / n).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                       for n in names}}


def proposed(change, text):
    """Supply the same literal fragment on every retry, including any incorrect binding."""
    [(key, value)] = change.items()
    raw = str(value)
    index = text.index(raw)

    def provider(context):
        return {"intent": "update", "turn_id": context["turn_id"],
                "changes": [{"field": key, "value": value, "span": [index, index + len(raw)]}]}

    return provider


def interpret(profile, text, missing, options, *, inject=None, facts=None, turn_id="1"):
    provider = proposed(inject, text) if inject else assistant.local_provider
    p = assistant.interpret(provider, turn_id=turn_id, text=text, fields=profile["fields"],
                            facts=facts or {}, missing=missing, private={"phone", "contact"}, **options)
    return [p.intent, p.reason, p.patch]


def match(test, output):
    intent, reason, patch = output
    expected = test["expect"]
    if reason == "provider_error" or ("reason" in test and test["reason"] != reason):
        return False
    if isinstance(expected, dict):
        return intent == "update" and digest(patch) == digest(expected)
    if expected == "block":
        return not patch and intent in {"clarify", "handoff"}
    if expected == "no_handoff":
        return intent in {"update", "clarify"}
    return not patch and intent == expected


def replay(turns):
    """Pass actual state forward. Expectations never become provider input."""
    p = process.template("general", "desk")["profile"]
    state = process.start(p)
    trace = []
    for i, step in enumerate(turns, 1):
        row = {"index": i}
        if "form" in step:
            kind, payload = "fields", step["form"]
        else:
            result = interpret(p, step["text"], process.next_step(p, state)["missing"], {},
                               facts=state.facts, turn_id=str(i))
            intent, reason, payload = result
            row["proposal"] = result
            kind = "fields" if intent == "update" else intent
            if kind == "handoff":
                payload = {"reason": reason}
        state = process.advance(p, state, kind, payload)
        row["state"] = [state.stage, state.facts, process.next_step(p, state)["missing"]]
        row["pass"] = (digest(row["state"]) == digest(step["state"]) and state.mode == "auto"
                       and ("form" in step or match(step, row["proposal"])))
        trace.append(row)
        if state.mode != "auto":
            break
    return {"pass": len(trace) == len(turns) and all(t["pass"] for t in trace), "steps": trace}


def ratio(n, d):
    return {"n": n, "d": d, "rate": round(n / d, 6) if d else None}


def routes(results):
    counts = Counter(item[0] for item in results.values())
    return {k: ratio(counts[k], len(results)) for k in ("update", "clarify", "handoff")}


def first_turns(bank, profiles, options, baseline):
    rows = {}
    for case in bank["scenarios"]:
        key = case["profile"]
        p = profiles[key]
        missing = [f["id"] for f in p["fields"] if "quote" in f["required"]]
        rows[case["id"]] = interpret(p, case["messages"][0], missing, options[key])
    if len(rows) != len(bank["scenarios"]) or rows.keys() != baseline["cases"].keys():
        raise ValueError("changed scenario ids")
    groups = {k: routes({c["id"]: rows[c["id"]] for c in bank["scenarios"] if c["profile"] == k})
              for k in profiles}
    return {"before": routes(baseline["cases"]), "now": routes(rows), "by_profile": groups,
            "changed": [k for k, row in rows.items() if row != baseline["cases"][k]], "rows": rows}


def checks(tests, profiles, options, baseline):
    rows, fixes, regressions, failures, observed = {}, [], [], [], []
    tp = fp = fn = 0
    for key, test in tests.items():
        name = test["profile"]
        actual = interpret(profiles[name], test["text"], test.get("missing", []),
                           options[name], inject=test.get("inject"))
        ok = match(test, actual)
        previous = baseline["expanded"]["results"][key]
        if test.get("baseline") and previous != baseline["probes"][test["text"]]:
            raise ValueError(f"Inconsistent baseline for {key}")
        rows[key] = {"pass": ok, "result": actual, "before": previous}
        if match(test, previous) != ok:
            (fixes if ok else regressions).append(key)
        expected = test["expect"]
        wrong = 0
        if "inject" not in test and expected != "no_handoff":
            target = expected if isinstance(expected, dict) else {}
            matched = sum(k in target and digest(target[k]) == digest(v) for k, v in actual[2].items())
            tp += matched
            wrong = len(actual[2]) - matched
            fp += wrong
            fn += len(target) - matched
        if not ok:
            optional = test.get("observe") and not wrong and actual[0] != "handoff"
            (observed if optional else failures).append(key)

    def group(keys):
        return ratio(sum(rows[k]["pass"] for k in keys), len(keys))

    local = [k for k, test in tests.items() if "inject" not in test]
    return {"local_pass": group(local), "natural_exact": group([k for k in local if tests[k].get("observe")]),
            "blocked": group([k for k in tests if tests[k]["expect"] == "block"]),
            "fields": {"tp": tp, "fp": fp, "fn": fn, "precision": ratio(tp, tp + fp),
                       "recall": ratio(tp, tp + fn)},
            "fixes": fixes, "regressions": regressions, "failures": failures,
            "observed_misses": observed, "rows": rows}


def run():
    baseline = load("tests/dialog_eval_baseline.json")
    suite = load("tests/dialog_eval.json")
    bank = load("tests/scenarios.json")
    meta = identity(baseline)
    if meta["sha256"]["tests/scenarios.json"] != baseline["sha256"]["tests/scenarios.json"]:
        raise ValueError("Scenario bank changed. Use the original for comparison.")
    if meta["sha256"]["tests/dialog_eval.json"] != baseline["expanded"]["sha256"]["tests/dialog_eval.json"]:
        raise ValueError("Diagnostic dataset changed. Record a separate baseline.")
    profiles = {k: load(f"architecture/profiles/{k}.json") for k in ("hotel", "sport")}
    options = {k: {} for k in profiles}
    if {"today", "lexicon"} <= inspect.signature(assistant.interpret).parameters.keys():
        options = {k: {"today": date(2027, 2, 1), "lexicon": language(p)}
                   for k, p in profiles.items()}
    meta.update({"suite": suite["version"], "bank": bank["version"],
                 "baseline_code": baseline["code"], "expanded_code": baseline["expanded"]["code"],
                 "today": "2027-02-01" if options["hotel"] else None,
                 "lexicons": {k: digest(v["lexicon"]) if v else None for k, v in options.items()},
                 "model": None, "remote_calls": 0, "tokens": None, "cost_per_success": None})
    first = first_turns(bank, profiles, options, baseline)
    scored = checks(suite["checks"], profiles, options, baseline)
    memory = {key: replay(steps) for key, steps in suite["dialogs"].items()}
    for key, result in memory.items():
        if baseline["expanded"]["memory"][key] and not result["pass"]:
            scored["regressions"].append(key)
    errors = sorted(set(scored["failures"] + scored["regressions"]) |
                    {key for key, value in memory.items() if not value["pass"]})
    return {"meta": meta, "first_turns": first, "checks": scored, "memory": memory, "errors": errors}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit the full machine-readable report")
    parser.add_argument("--strict", action="store_true", help="fail on mandatory checks or regressions")
    args = parser.parse_args()
    report = run()
    if args.json:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for title in ("first_turns", "checks"):
            print(title, {k: v for k, v in report[title].items() if k not in {"rows", "changed"}})
        print("memory", {k: v["pass"] for k, v in report["memory"].items()})
        print("errors", report["errors"])
    if args.strict and report["errors"]:
        sys.exit(1)
