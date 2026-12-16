"""Post-run audit for one completed AXON 0.9 core comparison. Offline only."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.model_pilot import APPROVED_PROFILES, code_hash, read_suite


def require(valid, check):
    if not valid:
        raise ValueError(check)


def audit_group(rows, cases, model):
    require([r["id"] for r in rows] == [c["id"] for c in cases], "scenario order")
    issues = Counter()
    counts = Counter()
    elapsed = []
    spend = Decimal(0)
    for row, case in zip(rows, cases, strict=True):
        turns, expected = row["turns"], case["turns"]
        require(row["profile"] == case["profile"] and row["repeat"] == 1, "profile or repetition")
        require(row["finished"] and 0 < len(turns) <= len(expected), "incomplete row")
        if len(turns) < len(expected):
            require(turns[-1]["mode"] != "auto", "missing turns")
        ok = len(turns) == len(expected) and all(not t["errors"] for t in turns)
        require(row["passed"] is ok, "dialogue grade")
        counts["passed"] += ok
        counts["skipped"] += len(expected) - len(turns)
        for i, step in enumerate(turns):
            want = expected[i]
            require(step["step"] == i + 1, "step number")
            errors = step["errors"]
            require(bool(step["mismatch"]) == ("fields" in errors), "field grade")
            require((step["stage"] != want["stage"]) == ("stage" in errors), "stage grade")
            require((step["quote_kgs"] != want.get("quote_kgs")) ==
                    bool({"missing_quote", "wrong_quote"} & set(errors)), "quote grade")
            require(bool(step["asked"] and step["asked"] not in want["ask"]) ==
                    ("extra_question" in errors), "question grade")
            if i:
                retained = {k for k, v in expected[i - 1]["facts"].items()
                            if k not in turns[i - 1]["mismatch"] and k in want["facts"]
                            and type(want["facts"][k]) is type(v) and v == want["facts"][k]}
                lost = retained.intersection(step["mismatch"])
                require(bool(lost) == ("context_loss" in errors), "memory grade")
                counts["retention_opportunities"] += len(retained)
                counts["lost"] += len(lost)
            counts["correct_quotes"] += bool(step["quote_kgs"]) and not errors
            counts["correct_steps"] += not errors
            counts["questions"] += bool(step["asked"])
            counts["answered_as_expected"] += step["asked"] in want["ask"]
            issues.update(errors)
            elapsed.append(step["ms"])
            for call in step["calls"]:
                require(call["resolved_model"] == model, "model")
                incoming, outgoing, cached, written = (call[k] for k in (
                    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"))
                require(all(type(n) is int and n >= 0 for n in (incoming, outgoing, cached, written))
                        and 0 < incoming <= 100_000 and cached + written <= incoming, "usage")
                # Recorded short-prompt rates, in billionths of a dollar per token.
                billed = Decimal(100 * incoming + 500 * outgoing - 90 * cached + 25 * written) / 10**9
                require(billed == Decimal(call["usd"]), "call cost")
                spend += billed
                counts["calls"] += 1
    elapsed.sort()
    return dict(dialogues=len(rows), turns=len(elapsed), **counts, errors=dict(issues),
                usd=str(spend), p50_ms=elapsed[(len(elapsed)-1)//2],
                p95_ms=elapsed[(95 * len(elapsed)-1)//100])


def audit(raw):
    data = json.loads(raw)
    cases, meta = read_suite("combined")
    require(data["mode"] == "live" and not data["smoke"] and data["code"] == code_hash(), "version")
    require(all(data[key] == value for key, value in meta.items())
            and data["profiles"] == APPROVED_PROFILES, "inputs")
    models = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5-5"}
    require(data["rows"].keys() == models.keys() and len(data["summary"]) == 2
            and {r["candidate"] for r in data["summary"]} == models.keys(), "panel")
    split = len(meta["holdout_ids"])
    result = {"sha256": sha256(raw).hexdigest()}
    for report in data["summary"]:
        name = report["candidate"]
        rows = data["rows"][name]
        require(report["complete"] and not report["stopped"] and report["model"] == models[name]
                and report["repeats"] == 1, "stopped or unexpected model")
        require(data["rates_per_million"][name] == [models[name], "0.10", "0.50", "0.01", "0.125"], "rates")
        combined = audit_group(rows, cases, models[name])
        require(all(combined[k] == report[k] for k in ("turns", "passed", "calls"))
                and combined["errors"] == report["issues"]
                and combined["p50_ms"] == report["p50_turn_ms"]
                and combined["p95_ms"] == report["p95_turn_ms"]
                and Decimal(combined["usd"]) == Decimal(report["total_usd"]), "summary")
        result[name] = dict(combined=combined,
                            holdout=audit_group(rows[:split], cases[:split], models[name]),
                            base=audit_group(rows[split:], cases[split:], models[name]))
    return result


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1]).read_bytes()), indent=2))

