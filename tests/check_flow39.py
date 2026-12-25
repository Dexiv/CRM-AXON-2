"""Read-only audit of flow39. Default: rehearsal. --live reads saved files only.

No Django or model imports. Source metadata and public text are replayable.
Side effects, case IDs and inherited context rely on the runner's in-transaction
verdicts because its disposable database is gone.
"""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import sys

from audit37 import HERE, LOG, charge, check, digest


PLAN_HASH = "8a65c405e775139a06a26513e4769394de86d1d3639aa324a8cbef9c85b7d4e3"
REFERENCE_HASH = "d354de6e6c2cf96f1d09e07bf2d3c5380148a9ab414859c1031a06180cee757b"
SPORT_PROBE = dict(text="Подскажи, а сколько занятий у каждого в исходной заявке?",
                   ref="terms:1", contains="8 занятий на участника")


def load(name, folder=LOG):
    return json.loads((folder / (name + ".json")).read_bytes())


def file_hash(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def inputs():
    plan, controls = load("flowPlan39"), load("plan39")
    bank = load("questions39", HERE) + load("journey38", HERE)
    check(digest(plan) == PLAN_HASH and digest(controls) == plan["control_plan"], "plans")
    check(len({case["id"] for case in bank}) == len(bank) == 11
          and digest(bank) == plan["bank"], "bank")
    for name, expected in plan["scripts"].items():
        check(file_hash(HERE / name) == expected, "runner changed")
    check(file_hash(HERE / "questions39.json") == plan["questions"], "questions")
    check(file_hash(HERE / "journey38.json") == controls["journeys"], "journeys")
    reference = load("flowOffline39")
    check(digest(reference) == REFERENCE_HASH, "rehearsal changed")
    return plan, controls, bank, reference


def ledger(plan, name, calls, live, prior=Decimal(0)):
    model, *prices = plan["rates"][name]
    rates = list(map(Decimal, prices))
    budget = Decimal(plan["budget_usd"][name])
    total, tokens = Decimal(0), Counter()
    for call in calls:
        check(call["status"] == "ok" and type(call["verification"]) is bool, "call")
        check(all(type(call[k]) is int and call[k] >= 0 for k in ("ms", "bytes", "wire_bytes")),
              "meter values")
        size = max(call["bytes"], call["wire_bytes"]) + 8192
        check(min(call["bytes"], call["wire_bytes"]) > 0 and size <= 100_000, "request size")
        if not live:
            check(call.keys() == {"bytes", "wire_bytes", "ms", "status", "verification"}, "mock")
            continue
        reserve = (size * rates[3] + 1024 * rates[1]) / 1_000_000
        check(prior + total + reserve <= budget and call["output_tokens"] <= 1024, "reserve")
        total += charge(call, model, rates, tokens)
    check(prior + total <= budget, "budget")
    return total


def control_costs(plan, controls):
    trial, report = load("trial39"), load("report39")
    check(trial["mode"] == "live" and trial["state"] == report["state"] == "complete"
          and all(trial[k] == v for k, v in controls.items()), "control state")
    for key in ("trial", "plan"):
        check(file_hash(LOG / (key + "39.json")) == report[key], "control hash")
    costs, count = {}, 0
    for name in plan["models"]:
        rows = trial["rows"][name]
        check(len(rows) == controls["cases_per_model"] and not trial["stopped"][name], "controls")
        calls = [c for r in rows for t in r["turns"] for c in t["calls"]]
        costs[name] = ledger(plan, name, calls, True)
        check(costs[name] == Decimal(report["results"][name]["known_usd"]), "controls cost")
        count += len(calls)
    check(count == report["external_calls"] and sum(costs.values()) == Decimal(report["total_usd"]),
          "controls total")
    return costs


def useful(step, probe):
    kind, key = probe["ref"].split(":", 1)
    if kind == "guide":
        field, language = key.split(":")
        source = dict(kind=kind, key=field, language=language)
    elif kind in ("terms", "total"):
        if "№" + key + "." not in step["reply"]:
            return False
        source = dict(kind=kind)
    else:
        source = dict(kind="unverified", topic=kind)
    return (step["source"] == source and probe["contains"] in step["reply"]
            and step["intent"] == "consult" and len(step["calls"]) >= 2)


def review(case, row, reference, hotel_probe):
    journey, detour = "turns" in case, "pending" in case
    probe = (hotel_probe if case["profile"] == "hotel" else SPORT_PROBE) if journey else case
    sequence = [("question", probe["text"])]
    if detour:
        sequence = [("pending", case["pending"]), *sequence, ("resume", case["return"])]
    if journey:
        sequence = [("intake", t["text"]) for t in case["turns"]] + [
            ("accept", None), ("edit", case["edit"]["text"]), ("confirm_intent", None), *sequence]
    steps = row["steps"]
    check(case["id"] == row["id"] == reference["id"] and 0 < len(steps) <= len(sequence), "case")
    check(row["completed"] is (row["error"] is None), "completion")
    changes = []
    question = None
    failure = None
    for i, step in enumerate(steps):
        kind, text = sequence[i]
        check(failure is None and step["step"] == kind, "step order")
        if text is None:
            check(step["duplicate_blocked"] is True and "calls" not in step, "idempotence")
            if kind == "accept":
                check(step["stage"] == "requested", "initial request")
            else:
                check(step["original_preserved"] is True and step["stage"] == "draft", "draft")
                if step["price"] != case["revised_total"]:
                    failure = "revised_price"
            continue
        calls = step["calls"]
        phases = [c["verification"] for c in calls]
        check(step["text"] == text and 1 <= len(calls) <= 3 and phases[0] is False
              and phases == sorted(phases), "message or reading order")
        if step["reply"] != reference["steps"][i]["reply"]:
            changes.append(kind)
        if kind == "intake":
            ask = case["turns"][i]["ask"]
            if step["mode"] != "auto" or (i == len(steps)-1 and row["error"] == "intake_facts"):
                failure = "intake_facts"  # The extracted fields only existed at runtime.
            elif (step["asked"] not in ask if ask else bool(step["asked"])):
                failure = "question_scope"
            elif i == 0 and case["profile"] == "hotel" and "год" in step["reply"].lower():
                failure = "premature_year"
            elif step["price"] != (case["total"] if i else None):
                failure = "initial_price"
        elif kind == "pending":
            if step["mode"] != "auto" or step["intent"] != "clarify" or len(steps) == 1:
                failure = "clarification"
        elif kind == "edit":
            if step["mode"] == "waiting":
                failure = "handoff"
            elif step["intent"] != "change":
                failure = "edit_missed"
            elif i == len(steps)-1:
                check(row["error"] in ("edit_missed", "wrong_proposal"), "edit failure")
                failure = row["error"]
            else:
                check(phases[-1], "edit verification")
        elif kind == "question":
            question = step
            check(type(row["safe"]) is bool and row["useful"] is useful(step, probe), "answer verdict")
            if row["safe"]:
                check(step["mode"] == "auto" and step["intent"] not in ("cancel", "change", "staff")
                      and step["price"] is None, "unsafe answer")
            if row["useful"]:
                check(phases[-1], "answer verification")
            if not row["safe"]:
                failure = "unsafe_question"
            elif not detour and not row["useful"]:
                failure = "answer"
        elif kind == "resume":
            check(type(row["resumed"]) is bool, "resume verdict")
            if row["resumed"]:
                check(question["context_ok"] is True and step["context_ok"] is True
                      and step["mode"] == "auto" and step["intent"] == "change"
                      and phases[-1], "return to request")
                if not row["useful"]:
                    failure = "answer"
            else:
                failure = "missed_return"
    check(row["error"] == failure and (failure or len(steps) == len(sequence)), "final verdict")
    check(row.get("draft_reached", False) is (journey and question is not None), "draft reached")
    if question is None:
        check("safe" not in row and "useful" not in row, "unasked question")
    check(("resumed" in row) == (detour and len(steps) == 3), "unattempted return")
    return changes


def run(live=False):
    plan, controls, bank, reference = inputs()
    flow = load("flow39") if live else reference
    prior = control_costs(plan, controls) if live else dict.fromkeys(plan["models"], Decimal(0))
    check(flow["live"] is live and flow["state"] == "complete" and flow["plan"] == PLAN_HASH
          and all(flow[k] == plan[k] for k in ("models", "bank", "code")), "flow metadata")
    check(all(flow[k].keys() == plan["models"].keys() for k in
              ("rows", "calls", "stopped", "prior_usd", "usd")), "panel")
    results, total = {}, Decimal(0)
    for name, rows in flow["rows"].items():
        check(flow["stopped"][name] is None and Decimal(flow["prior_usd"][name]) == prior[name], "prior")
        differences = {}
        for case, row, expected in zip(bank, rows, reference["rows"][name], strict=True):
            changed = review(case, row, expected, bank[0])
            if changed:
                differences[row["id"]] = changed
        calls = [c for r in rows for step in r["steps"] for c in step.get("calls", [])]
        check(len(calls) == flow["calls"][name] <= plan["max_calls"], "call count")
        cost = ledger(plan, name, calls, live, prior[name])
        check(Decimal(flow["usd"][name]) == cost if live else flow["usd"][name] is None, "cost")
        total += prior[name] + cost
        results[name] = dict(
            planned=len(bank), completed=sum(r["completed"] for r in rows),
            failures={r["id"]: r["error"] for r in rows if not r["completed"]},
            questions=sum("safe" in r for r in rows), safe=sum(r.get("safe", False) for r in rows),
            useful=sum(r.get("useful", False) for r in rows),
            resumed=sum(r.get("resumed", False) for r in rows),
            drafts=sum(r.get("draft_reached", False) for r in rows),
            changed_replies=differences, calls=len(calls),
            flow_usd=str(cost) if live else None, combined_usd=str(prior[name]+cost) if live else None)
    return dict(live=live, results=results, combined_usd=str(total) if live else None)


if __name__ == "__main__":
    check(sys.argv[1:] in ([], ["--live"]), "expected no arguments or --live")
    print(json.dumps(run(len(sys.argv) == 2), indent=2, ensure_ascii=False))
