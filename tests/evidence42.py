"""Validate costs and partial responses without changing frozen grades."""
from decimal import Decimal
from unittest.mock import patch

from check_stage40 import check


def ledger(plan, name, calls, live):
    model, *prices = plan["rates"][name]
    standard, output, cached, write = map(Decimal, prices)
    limit = Decimal(plan["remaining"][name])
    cap = plan.get("caps", {}).get(name, 1024)
    check(cap == 1024 or (cap == 2048 and name == "anthropic"), "cap")
    total = Decimal(0)
    check(len(calls) <= plan["max_calls"], "лимит вызовов")
    for i, call in enumerate(calls, 1):
        label = f"{name}, вызов {i}"
        base = {"status", "verification", "ms", "bytes", "wire_bytes"}
        if cap != 1024:
            base.add("output_cap")
            check(call.get("output_cap") == cap, label)
        if call["status"] == "output_limit":
            base.update(("failure_code", "stop_reason"))
            check(live and call["failure_code"] == "output_limit", label)
            if name == "openai":
                base.add("provider_status")
                check(call["provider_status"] == "incomplete" and call["stop_reason"] == "max_output_tokens", label)
            else:
                check(name == "anthropic" and call["stop_reason"] == "max_tokens", label)
        else:
            check(call["status"] == "ok", label)
        counts = ["input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"]
        check(call.keys() == (base.union(counts, {"resolved_model", "usd"}) if live else base), label)
        check(type(call["verification"]) is bool, label)
        for key in ["ms", "bytes", "wire_bytes"] + (counts if live else []):
            check(type(call[key]) is int and call[key] >= 0, label)
        reserve = 8192 + max(call["bytes"], call["wire_bytes"])
        check(min(call["bytes"], call["wire_bytes"]) > 0 and reserve <= 100000, label)
        if not live:
            continue
        check(call["resolved_model"] == model == plan["models"][name], label)
        check(total + (reserve * write + cap * output) / 1000000 <= limit, label)
        inp, out, hit, created = (call[k] for k in counts)
        check(0 < inp <= 100000 and hit + created <= inp and out <= cap, label)
        cost = ((inp-hit-created)*standard + out*output + hit*cached + created*write) / 1000000
        check(cost == Decimal(call["usd"]), label + " — сумма")
        total += cost
    check(total <= limit, name + " — бюджет")
    return total


def validate(stage, record, meta, live):
    for rows in record["rows"].values():
        for row in rows:
            for step in row["steps"]:
                for field in ("accepted", "offered", "duplicate", "safe", "bound", "context_ok", "resume"):
                    check(type(step[field]) is bool, field)
                for call in step["calls"]:
                    if call["status"] != "ok":
                        check(call is step["calls"][-1] and step is row["steps"][-1]
                              and row["error"] and not row["completed"]
                              and step["reason"] in ("provider_error", "output_limit", "disagreement")
                              and any(c["code"]=="output_limit" for c in step["checks"]), "truncation verdict")
    with patch.object(stage.prior.audit, "ledger", ledger):
        results = stage.check(record, meta, live)
    for name, stats in results.items():
        bank = stage.base.items()
        pairs = [(s, t) for row, case in zip(record["rows"][name], bank, strict=True)
                 for s, t in zip(row["steps"], case["turns"])]
        stats.update(output_limits=sum(c["status"]=="output_limit" for s,t in pairs for c in s["calls"]),
                     accepted_mismatch=sum(s["accepted"] != (t["script"]["intent"]=="accept_help") for s,t in pairs),
                     requested_completed=sum(stage.requested(t) and s["mode"]=="waiting"
                                             and s["reason"]=="interpreted" for s,t in pairs))
    return results

