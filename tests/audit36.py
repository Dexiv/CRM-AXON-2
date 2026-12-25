"""Offline cross-check of the complete 0.36 trial. Standard library only, no provider."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
LOG = HERE.parent / "outputs" / "pilot"


def check(ok, label):
    if not ok:
        raise ValueError(label)


def audit(plan, trial, report, bank):
    check(trial["mode"] == "live" and trial["state"] == report["state"] == "complete", "partial run")
    check(all(trial[k] == v for k,v in plan.items()) and report["code"] == plan["code"], "version")
    check(len(bank) == plan["cases_per_model"] == len({c["id"] for c in bank}), "bank")
    check(set(plan["models"]) == set(trial["rows"]) == set(report["results"]), "panel")
    panel = {}
    for name, model in plan["models"].items():
        check(not trial["stopped"][name], "provider stopped")
        rows, result = trial["rows"][name], report["results"][name]
        rates = plan["rates_per_million"][name]
        check(rates[0] == model, "catalogue")
        costs = list(map(Decimal, rates[1:]))
        counters, tok = Counter(), Counter()
        charges = Decimal(0)
        for case, row in zip(bank, rows, strict=True):
            check((row["id"],row["profile"]) == (case["id"],case["profile"]), "pair order")
            check(row["passed"] == all(t["passed"] for t in row["turns"]), "case verdict")
            counters["passed"] += row["passed"]
            previous = None
            for spec, observed in zip(case["turns"],row["turns"],strict=True):
                calls = observed["calls"]
                check(1 <= len(calls) <= 3 and not calls[0]["verification"], "read count")
                check(observed["passed"] == (not observed["errors"]), "verdict")
                if observed["passed"]:
                    check(observed["intent"] == spec["intent"] and observed["reason"] == "interpreted"
                          and observed["waiting"] == (spec["intent"] == "staff")
                          and observed["proposal"] == bool(spec["target"]), "decision")
                    if observed["proposal"] or observed["waiting"]:
                        check(calls[-1]["verification"], "missing verification")
                if previous:
                    if previous["proposal"]:
                        check(observed["stale_checked"], "prior proposal")
                    if previous["intent"] == "clarify" and previous["reason"] == "interpreted":
                        check(observed["previous"], "context")
                        counters["context_sent"] += 1
                        counters["context_resolved"] += observed["passed"]
                previous = observed
                counters["turns"] += 1
                counters["passed_turns"] += observed["passed"]
                counters["handoffs"] += observed["waiting"]
                counters["stale_checks"] += observed["stale_checked"]
                counters["proposals"] += observed["proposal"]
                counters["targets_expected"] += bool(spec["target"])
                counters["targets_correct"] += bool(spec["target"] and observed["proposal"]
                                                   and "wrong_target" not in observed["errors"])
                for call in calls:
                    check(call["resolved_model"] == model, "model")
                    counters["calls"] += 1
                    read, write = call["cache_read_tokens"], call["cache_write_tokens"]
                    counts = [call["input_tokens"]-read-write,call["output_tokens"],read,write]
                    check(all(type(x) is int and x>=0 for x in counts), "token counts")
                    tok.update(dict(zip(("uncached_input","output","cache_read","cache_write"),counts)))
                    amount = sum(n*p for n,p in zip(counts,costs,strict=True))/1_000_000
                    check(amount == Decimal(call["usd"]), "charge")
                    charges += amount
        for field in ("passed","turns","passed_turns","handoffs","stale_checks","proposals","calls"):
            check(counters[field] == result[field], field)
        check(charges == Decimal(result["known_usd"]) <= Decimal(plan["budget_usd"][name]), "ledger")
        panel[name] = dict(counters, tokens=dict(tok), usd=str(charges))
    check(sum(Decimal(v["usd"]) for v in panel.values()) == Decimal(report["total_usd"]), "total")
    check(sum(v["calls"] for v in panel.values()) == report["external_calls"], "total calls")
    return panel


def run():
    plan, trial, report = [json.loads((LOG/f"{s}36.json").read_bytes()) for s in ("plan","trial","report")]
    for key in ("plan","trial"):
        data = (LOG/f"{key}36.json").read_bytes().replace(b"\r\n",b"\n")
        check(sha256(data).hexdigest() == report[key], "file hash")
    bank = []
    for filename in ("fresh36.json","edges36.json","fresh35.json"):
        for row in json.loads((HERE/filename).read_bytes()):
            bank.append(row if "turns" in row else dict(id=row["id"],profile=row["profile"],turns=[row]))
    return audit(plan,trial,report,bank)


if __name__ == "__main__":
    print(json.dumps(run(),indent=2))
