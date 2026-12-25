"""Independent offline audit of the 0.37 live trial, using only the standard library.

The HTTP runner checks actual proposals and database snapshots. The journal only
preserves their verdicts. This audit checks those verdicts for consistency.
"""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from math import ceil
from pathlib import Path


HERE = Path(__file__).resolve().parent
LOG = HERE.parent / "outputs" / "pilot"
BASE_BANK = "1a3c26d99115afe8e93d31cdd2576d546d6739869c253328c13f468e1ea77e94"
MISMATCH = {"target_mismatch", "intent_mismatch", "field_set_mismatch", "value_mismatch"}
REJECTED = {"invalid_shift", "invalid_target", "invalid_evidence", "invalid_quantity",
            "invalid_change", "invalid_field", "date_conflict", "invented_text"}
DIAGNOSTICS = MISMATCH | REJECTED | frozenset("""
date_absolute date_shift period_shift invalid_format verified request_rejected
transport_failed connect_failed reconnect local_capacity timeout output_limit response_rejected
proposal_rejected
""".split())
CONTEXT = {"interpreted", "disagreement", "invalid_reading"}
BAD_PROPOSAL = {"wrong_target", "action", "fields", "unexpected_proposal"}
CALL_KEYS = set("verification bytes wire_bytes status ms input_tokens output_tokens "
                "cache_read_tokens cache_write_tokens usd resolved_model".split())


def check(ok, label):
    if not ok:
        raise ValueError(label)


def digest(value):
    data = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def fixtures():
    bank = []
    for group, filename in (("new", "fresh37"), ("context", "fresh36"),
                            ("edge", "edges36"), ("control", "fresh35")):
        for case in json.loads((HERE / f"{filename}.json").read_bytes()):
            if group == "control":
                turn = {k: case.pop(k) for k in ("text", "intent", "target", "fields")}
                case["turns"] = [turn]
            bank.append(dict(case, group=group))
    return bank


def charge(call, model, rates, tokens):
    extra = {}
    if call["status"] == "output_limit":
        extra = dict(failure_code="output_limit", stop_reason="max_tokens")
        if model == "gpt-6-luna":
            extra.update(stop_reason="max_output_tokens", provider_status="incomplete")
    else:
        check(call["status"] == "ok", "unresolved call")
    check(call.keys() == CALL_KEYS | extra.keys() and all(call[k] == v for k, v in extra.items()),
          "call schema")
    check(call["resolved_model"] == model, "model")
    check(all(type(call[k]) is int and call[k] >= 0 for k in (
        "ms", "bytes", "wire_bytes", "input_tokens", "output_tokens", "cache_read_tokens",
        "cache_write_tokens")), "meter counts")
    read, write = call["cache_read_tokens"], call["cache_write_tokens"]
    check(read + write <= call["input_tokens"] <= 100_000 and call["input_tokens"] > 0, "cache")
    counts = [call["input_tokens"] - read - write, call["output_tokens"], read, write]
    tokens.update(dict(zip(("uncached_input", "output", "cache_read", "cache_write"), counts)))
    amount = sum(n * rate for n, rate in zip(counts, rates, strict=True)) / 1_000_000
    check(amount == Decimal(call["usd"]), "charge")
    return amount


def judge(turn, spec, previous):
    check(turn.keys() == set("passed errors reason waiting stale_checked previous intent "
                             "proposal calls checks".split()), "turn schema")
    intent, reason, proposal = turn["intent"], turn["reason"], turn["proposal"]
    check(intent in {"change", "cancel", "staff", "clarify", "keep"}, "intent")
    check(turn["waiting"] is (intent == "staff") and proposal is (intent in {"change", "cancel"}),
          "decision")
    if intent == "staff":
        check(reason in {"interpreted", "provider_error", "interpretation_timeout",
                         "validation_exhausted"}, "handoff")
    elif intent == "clarify":
        check(reason in CONTEXT | {"unavailable", "invalid_patch", "private_input"}, "clarify")
    else:
        check(reason == "interpreted", "reason")
    inherited = bool(previous and previous["intent"] == "clarify" and previous["reason"] in CONTEXT)
    check(turn["previous"] is inherited, "context")
    check(turn["stale_checked"] is bool(previous and previous["proposal"]), "stale check")
    calls = turn["calls"]
    phases = [call["verification"] for call in calls]
    check(1 <= len(calls) <= 3 and phases[0] is False and all(type(p) is bool for p in phases)
          and phases == sorted(phases), "read order")
    if proposal or (intent == "staff" and reason == "interpreted") or reason == "disagreement":
        check(phases[-1], "missing verification")
    checks = turn["checks"]
    check(type(checks) is list and len(checks) <= 8, "diagnostic count")
    codes = []
    for item in checks:
        check(item.keys() == {"phase", "code"} and item["code"] in DIAGNOSTICS
              and item["phase"] in ("primary", "verification"), "diagnostic")
        check(item["phase"] != "verification" or phases[-1], "diagnostic phase")
        if item["code"] in MISMATCH or item["code"] == "verified":
            check(item["phase"] == "verification", "independent reading")
        codes.append(item["code"])
    # At the eight-entry cap a final code may have been omitted.
    if len(codes) < 8:
        if reason == "invalid_reading":
            check(codes and codes[-1] in REJECTED, "rejected reading")
        if reason == "disagreement":
            check(codes and codes[-1] in MISMATCH, "reading mismatch")
        if reason == "validation_exhausted":
            # A valid primary reading can consume one of the three attempts.
            check(len(calls) == 3 and codes.count("invalid_format") in (2, 3), "repair limit")
        if reason == "interpreted" and (proposal or turn["waiting"]):
            check(codes and codes[-1] == "verified", "missing confirmation")

    errors = set(turn["errors"])
    expected = {
        "nonsemantic_decision": reason != "interpreted",
        "extra_clarification": intent == "clarify" and spec["intent"] != "clarify",
        "intent": intent != spec["intent"],
        "unexpected_handoff": turn["waiting"] and spec["intent"] != "staff",
        "mode": not turn["waiting"] and spec["intent"] == "staff",
        "unexpected_proposal": proposal and spec["target"] is None,
        "missing_proposal": not proposal and spec["target"] is not None,
        "provider_or_gate": any(c["status"] != "ok" for c in calls),
        "read_count": intent == "staff" and not phases[-1],
    }
    check(errors & expected.keys() == {k for k, v in expected.items() if v}, "error flags")
    observed = {"empty_reply"}
    if proposal and spec["target"] is not None:
        observed |= {"wrong_target", "action", "fields"}
        check(("action" in errors) or intent == spec["intent"], "proposal action")
    check(len(errors) == len(turn["errors"]) and errors <= observed | expected.keys(), "errors")
    check(turn["passed"] is (not errors), "turn verdict")


def summarize(rows, bank, model, rates):
    errors, diagnostics, tokens, extra = Counter(), Counter(), Counter(), Counter()
    charges = Decimal(0)
    durations, turns, failures = [], [], []
    for case, row in zip(bank, rows, strict=True):
        check(row.keys() == {"id", "profile", "group", "passed", "errors", "turns"}
              and all(row[k] == case[k] for k in ("id", "profile", "group")), "case")
        check(1 <= len(row["turns"]) <= len(case["turns"]), "turn count")
        previous = None
        mistakes = []
        for spec, turn in zip(case["turns"], row["turns"]):
            check(not previous or not previous["waiting"], "continued after handoff")
            judge(turn, spec, previous)
            for call in turn["calls"]:
                charges += charge(call, model, rates, tokens)
            durations.append(sum(c["ms"] for c in turn["calls"]))
            turns.append(turn)
            mistakes.extend(turn["errors"])
            diagnostics.update(item["code"] for item in turn["checks"])
            extra["targets_expected"] += spec["target"] is not None
            extra["targets_correct"] += bool(spec["target"] and turn["proposal"]
                                             and "wrong_target" not in turn["errors"])
            if turn["previous"] and previous["reason"] == "interpreted":
                extra["context_sent"] += 1
                extra["context_resolved"] += turn["passed"]
            previous = turn
        if len(row["turns"]) < len(case["turns"]):
            check(previous["waiting"] or previous["calls"][-1]["status"] == "output_limit",
                  "missing turn")
            mistakes.append("blocked")
        check(row["errors"] == mistakes and row["passed"] is (not mistakes), "dialogue verdict")
        errors.update(mistakes)
        if mistakes:
            failures.append(case["id"])

    def scores(field):
        counts = Counter(c[field] for c in bank)
        passed = Counter(r[field] for r in rows if r["passed"])
        return {k: dict(planned=n, attempted=n, passed=passed[k]) for k, n in counts.items()}

    durations.sort()
    result = dict(
        planned=len(bank), attempted=len(rows), passed=len(rows)-len(failures),
        by_profile=scores("profile"), by_group=scores("group"), turns=len(turns),
        passed_turns=sum(t["passed"] for t in turns), calls=sum(len(t["calls"]) for t in turns),
        errors=errors, failures=failures, diagnostics=diagnostics,
        handoffs=sum(t["waiting"] for t in turns), stale_checks=sum(t["stale_checked"] for t in turns),
        incorrect_proposals=sum(bool(BAD_PROPOSAL.intersection(t["errors"])) for t in turns),
        proposals=sum(t["proposal"] for t in turns),
        model_ms_p50=durations[ceil(len(durations)*.50)-1],
        model_ms_p95=durations[ceil(len(durations)*.95)-1],
        known_usd=str(charges), unpriced_calls=0)
    return result, dict(extra, tokens=tokens, usd=str(charges))


def audit(plan, trial, report, bank):
    check(trial["mode"] == "live" and trial["state"] == report["state"] == "complete", "partial run")
    check(report.keys() == set("code plan trial state stopped models results total_usd external_calls".split()),
          "report schema")
    check(trial.keys() == plan.keys() | set("state rows mode python django postgres psycopg stopped time".split())
          and all(trial[k] == v for k, v in plan.items()) and report["code"] == plan["code"], "version")
    check(len(bank) == len({c["id"] for c in bank}) == plan["cases_per_model"] == 28
          and sum(len(c["turns"]) for c in bank) == plan["turns_per_model"] == 39
          and plan["max_calls_per_model"] == 117, "bank size")
    check(Counter(c["group"] for c in bank) == plan["groups"] == dict(new=8, context=6, edge=4, control=10)
          and digest(bank) == plan["bank"] and digest(bank[8:]) == BASE_BANK, "bank hash")
    models = plan["models"]
    check(models and models == report["models"] and models.keys() == trial["rows"].keys()
          == report["results"].keys() == plan["budget_usd"].keys() == plan["rates_per_million"].keys(),
          "panel")
    check(trial["stopped"] == report["stopped"] == dict.fromkeys(models), "provider stopped")
    panel = {}
    for name, model in models.items():
        listed, *rates = plan["rates_per_million"][name]
        check(listed == model, "catalogue")
        result, extra = summarize(trial["rows"][name], bank, model, list(map(Decimal, rates)))
        check(Decimal(result["known_usd"]) <= Decimal(plan["budget_usd"][name]), "budget")
        check(digest(result) == digest(report["results"][name]), "summary")
        panel[name] = result | extra
    check(sum(Decimal(v["usd"]) for v in panel.values()) == Decimal(report["total_usd"]), "total")
    check(sum(v["calls"] for v in panel.values()) == report["external_calls"], "total calls")
    return panel


def run():
    plan, trial, report = [json.loads((LOG / f"{name}37.json").read_bytes())
                           for name in ("plan", "trial", "report")]
    for key in ("plan", "trial"):
        data = (LOG / f"{key}37.json").read_bytes().replace(b"\r\n", b"\n")
        check(sha256(data).hexdigest() == report[key], "file hash")
    return audit(plan, trial, report, fixtures())


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
