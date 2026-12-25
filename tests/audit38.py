"""Replay the 0.38 journal without a database, model credentials or application code.

Proposal contents and database snapshots are checked at runtime. Only their
verdicts, the diagnostic codes and the provider meters survive in the journal.
"""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from unittest.mock import patch

import audit37
from audit37 import HERE, LOG, check, digest


BASE_BANK = "e3699373b0a09d8295002b855824366e31f71b2c850e319b19f71faef7afc8ab"
MODELS = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5-5"}
BUDGET = {"openai": "0.040", "anthropic": "0.060"}
RATES = ["0.10", "0.50", "0.01", "0.125"]
MISMATCH = audit37.MISMATCH | {"operation_mismatch"}
REJECTED = audit37.REJECTED | {"numeric_conflict", "partial_number"}
DIAGNOSTICS = audit37.DIAGNOSTICS | MISMATCH | REJECTED | {
    "number_set", "number_delta", "reference_hint"}


def fixtures():
    fresh = json.loads((HERE / "fresh38.json").read_bytes())
    return [dict(case, group="fresh38") for case in fresh] + audit37.fixtures()


def check_plan(plan, bank):
    turns = sum(len(case["turns"]) for case in bank)
    check(len(bank) == len({c["id"] for c in bank}) == plan["cases_per_model"] == 36
          and plan["turns_per_model"] == turns and plan["max_calls_per_model"] == 3 * turns,
          "bank size")
    check(Counter(c["group"] for c in bank) == plan["groups"]
          == dict(fresh38=8, new=8, context=6, edge=4, control=10)
          and digest(bank) == plan["bank"] and digest(bank[8:]) == plan["controls"] == BASE_BANK,
          "bank hash")
    previous = json.loads((LOG / "plan37.json").read_bytes())
    check(previous["bank"] == BASE_BANK and all(previous[k] == plan[k] for k in
          ("profiles", "cases", "guides", "clock", "pass_rule")), "paired protocol")
    check(plan["models"] == MODELS and plan["budget_usd"] == BUDGET
          and plan["rates_per_million"] == {k: [v, *RATES] for k, v in MODELS.items()},
          "panel or spending limits")


def check_ledger(rows, budget):
    """Reconstruct the pre-send reservation as well as the final charge."""
    _, output, _, write = map(Decimal, RATES)
    spent = Decimal(0)
    for row in rows:
        calls = [call for turn in row["turns"] for call in turn["calls"]]
        for i, call in enumerate(calls):
            check(call["status"] == "ok" or i == len(calls) - 1, "continued after output limit")
            size = max(call["bytes"], call["wire_bytes"]) + 8192
            check(min(call["bytes"], call["wire_bytes"]) > 0 and size <= 100_000
                  and call["output_tokens"] <= 1024, "request bounds")
            reserve = (size * write + 1024 * output) / 1_000_000
            check(spent + reserve <= budget, "pre-send reserve")
            spent += Decimal(call["usd"])
    check(spent <= budget, "provider budget")
    return spent


def check_trace(turn):
    checks = turn["checks"]
    phases = [item["phase"] for item in checks]
    check(phases == sorted(phases), "diagnostic order")
    for i, item in enumerate(checks):
        code = item["code"]
        if code in REJECTED | MISMATCH | {"verified"}:
            check(i == len(checks) - 1, "continued after final reading")
            check((item["phase"] == "verification") == turn["calls"][-1]["verification"],
                  "final reading phase")
            if turn["reason"] != "interpretation_timeout":
                if code in REJECTED:
                    check(turn["reason"] == "invalid_reading", "rejected reading")
                elif code in MISMATCH:
                    check(turn["reason"] == "disagreement", "disagreement")
                else:
                    check(turn["proposal"] or turn["waiting"]
                          or turn["reason"] in {"invalid_patch", "unavailable"}, "verified action")


def audit(plan, trial, report, bank):
    check_plan(plan, bank)
    check(trial["mode"] == "live" and trial["state"] == report["state"] == "complete", "partial run")
    check(report.keys() == set("code plan trial state stopped models results total_usd external_calls".split()),
          "report schema")
    check(trial.keys() == plan.keys() | set("state rows mode python django postgres psycopg stopped time".split())
          and all(trial[k] == v for k, v in plan.items()) and report["code"] == plan["code"], "version")
    check(report["models"] == MODELS and trial["rows"].keys() == report["results"].keys()
          == MODELS.keys(), "panel")
    check(trial["stopped"] == report["stopped"] == dict.fromkeys(MODELS), "provider stopped")
    panel = {}
    for name, model in MODELS.items():
        rows = trial["rows"][name]
        # The historical auditor keeps its own allowlist outside this scope.
        with patch.multiple(audit37, REJECTED=REJECTED, MISMATCH=MISMATCH, DIAGNOSTICS=DIAGNOSTICS):
            result, extra = audit37.summarize(rows, bank, model, list(map(Decimal, RATES)))
        for row in rows:
            for turn in row["turns"]:
                check_trace(turn)
        check(check_ledger(rows, Decimal(BUDGET[name])) == Decimal(result["known_usd"]), "ledger")
        check(digest(result) == digest(report["results"][name]), "summary")
        panel[name] = result | extra
    check(sum(Decimal(v["usd"]) for v in panel.values()) == Decimal(report["total_usd"])
          <= Decimal("0.10"), "total")
    check(sum(v["calls"] for v in panel.values()) == report["external_calls"], "total calls")
    return panel


def run():
    report = json.loads((LOG / "report38.json").read_bytes())
    inputs = {}
    for key in ("plan", "trial"):
        data = (LOG / f"{key}38.json").read_bytes().replace(b"\r\n", b"\n")
        check(sha256(data).hexdigest() == report[key], "file hash")
        inputs[key] = json.loads(data)
    return audit(inputs["plan"], inputs["trial"], report, fixtures())


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
