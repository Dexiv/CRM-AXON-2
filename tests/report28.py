"""Recompute both arms of the synthetic 0.28 pilot from read-only traces."""
import json
from collections import Counter
from decimal import Decimal
import sys

from metrics28 import summarize
from report23 import frozen
from pilot28 import BASE, LIMITS, BANKS, OUT, PANEL, PROFILES, GUIDE_HASH, MODELS, FOLDER
from pilot28 import pilot, cases, require


def check_trace(target, turn):
    """Cross-check state deductions before trusting any aggregate or the saved success bit."""
    require(len(turn["calls"]) <= 3, "per-turn call limit")
    if turn["mode"] == "blocked":
        return
    flags = set(turn["errors"])
    q = turn["asked"]
    staff = target["mode"] == "waiting"
    observed = turn["mode"] == "waiting"
    fields = set(turn["mismatch"])
    require(("fields" in flags) == bool(fields), "field mismatch flag")
    require(("extra_question" in flags) == bool(q and q not in target["ask"]), "question mismatch")
    require(("missing_question" in flags) ==
            bool(target["ask"] and not q and not turn.get("deferred_question")), "missing question flag")
    require(("unexpected_handoff" in flags) == (observed and not staff)
            and ("missed_handoff" in flags) == (staff and not observed), "handoff mismatch")
    require(("stage" in flags) == (target["stage"] != turn["stage"]), "stage mismatch")
    require(bool({"missing_quote","wrong_quote"} & flags) ==
            (target.get("quote_kgs") != turn["quote_kgs"]), "price mismatch")
    require(("no_inference" in flags) == (not turn["calls"]), "missing model call")
    require(type(turn["ms"]) is int and turn["ms"] >= 0, "turn duration")
    for call in turn["calls"]:
        require(type(call["ms"]) is int and call["ms"] >= 0, "request duration")


def audit(name, plan, rows, bank):
    summary = summarize(name, bank, rows)
    billed = summary["billing"]
    calls = [c for row in rows for t in row["turns"] for c in t["calls"]]
    require(len(calls) <= plan["max_calls"] and
            sum("timeout_reserve_usd" in c for c in calls) <= plan["allowance"], "call limit")
    require(Decimal(billed["known_usd"]) + Decimal(billed["reserve_usd"]) <= Decimal(plan["budget"][name]),
            "over budget")
    for call in calls:
        require(call["resolved_model"] in (MODELS[name], None) and
                all(type(call[k]) is int and 0 < call[k] <= 192*1024 for k in ("bytes", "wire_bytes")),
                "unverified transport")
    failures, repeat, causes, reference = {}, [], Counter(), {}
    for case, row in zip(bank, rows):
        seen = set()
        for target, turn in zip(case["turns"],row["turns"]):
            check_trace(target, turn)
            ref = f"{case['id']}/{turn['step']}"
            q = turn.get("asked")
            if q and q in seen:
                repeat.append(dict(ref=ref, field=q, already_known=q in target["facts"],
                                   alternatives=sorted(set(target["ask"])-seen)))
            if q:
                seen.add(q)
            if turn["mode"] == "blocked":
                failures[ref] = ["reply_context"]
                continue
            if turn["mode"] == "waiting" and target["mode"] == "auto":
                technical = {"timeout","transport_failed","local_capacity","connect_failed","output_limit",
                             "proposal_rejected","response_rejected","request_rejected","evidence_not_found",
                             "field_set_mismatch","value_mismatch","evidence_mismatch","misplaced_guide"}
                codes = [x["code"] for x in turn.get("checks", []) if x["code"] in technical]
                causes[codes[-1] if codes else turn["reason"] or "unspecified"] += 1
            flags = list(turn["errors"])
            if summary["guides"].get(ref) == "wrong_locale":
                flags.append("wrong_locale")
            if flags:
                failures[ref] = flags
        if case["id"] == "hotel_28_return":
            turns = row["turns"]
            focus = bool(turns and turns[0]["asked"] == "adults")
            complete = len(turns) == len(case["turns"])
            matching = complete and turns[-1]["calls"] and (
                turns[-1]["calls"][0].get("proposal",{}).get("focused") == ["adults"])
            reference = dict(focus=focus, reached=complete, focus_at_return=bool(matching),
                             strict=bool(focus and matching and summary["strict_by_case"][case["id"]]))
    outcomes = summary["strict_by_case"]
    groups = {}
    for profile in sorted({c["profile"] for c in bank}):
        group = [outcomes[c["id"]] for c in bank if c["profile"] == profile]
        groups[profile] = dict(planned=len(group), observed=sum(r is not None for r in group),
                               passed=group.count(True))
    ordinary = [outcomes[c["id"]] for c in bank[2:]]
    # Repeated field IDs do not necessarily mean questions about known values.
    return dict(summary, failures=failures, repeated_fields=repeat, long_return=reference,
                independent_cases=dict(planned=len(ordinary),strict_passed=ordinary.count(True)),
                by_profile=groups,unexpected_causes=dict(causes))


def evaluate(arm):
    plan_file, raw_file = (OUT/f"{prefix}28-{arm}.json" for prefix in ("plan", "trial"))
    plan, log = (json.loads(f.read_bytes()) for f in (plan_file, raw_file))
    bank = cases()
    require(log["mode"] == "live" and log["state"] in ("complete","stopped")
            and all(log[k] == val for k,val in plan.items()), "unfinished or changed log")
    require(plan["allowance"] == 3 and plan["max_calls"] == 3 * sum(len(c["turns"]) for c in bank)
            and plan["clock"] == pilot.START.isoformat(), "limits or clock differ")
    require(plan["arm"] == arm and plan["models"] == MODELS and plan["profiles"] == PROFILES
            and plan["guides"] == GUIDE_HASH and plan["cases"] == pilot.digest(bank)
            and plan["budget"] == dict(zip(PANEL, LIMITS[arm]))
            and plan["rates"] == {k:list(pilot.RATES[k]) for k in PANEL}, "settings differ")
    scripts = {*BANKS, "pilot23.py", "pilot26.py", "pilot28.py", "metrics28.py"}
    require(plan["scripts"] == {n:pilot.file_hash(FOLDER/n) for n in scripts}, "scoring drift")
    expected_plan = {"first": "ec00d62cbc227d9cb0133751b959ab2bbcbeddde404b5ceae2a9ae93b49c0ce1",
                     "repeat": "42e12a046989aedfdc51d137558a985929964f5f4cfec5c3bc0b2e5ec85d6aa7"}
    require(pilot.digest(plan) == expected_plan[arm], "unregistered panel")
    if arm == "first":
        require(plan["code"] == BASE, "different baseline")
    frozen(plan["code"])
    results = {}
    for name in PANEL:
        rows = log["rows"][name]
        require(log["stopped"][name] or len(rows) == len(bank), "missing results")
        results[name] = audit(name,plan,rows,bank)
    return dict(code=plan["code"], cases=plan["cases"], stopped=log["stopped"], results=results,
                plan_hash=pilot.file_hash(plan_file), log_hash=pilot.file_hash(raw_file))


def report(arms):
    data = {k:evaluate(k) for k in arms}
    if len(arms) == 2:
        delta = {}
        for n in PANEL:
            a,b = (data[k]["results"][n]["strict_by_case"] for k in arms)
            delta[n] = dict(gained=[i for i in a if a[i] is False and b[i] is True],
                            lost=[i for i in a if a[i] is True and b[i] is False])
        data["paired"] = delta
    totals = [data[k]["results"][n]["billing"] for k in arms for n in PANEL]
    known = sum(Decimal(b["known_usd"]) for b in totals)
    data.update(known_usd=str(known), unknown_calls=sum(b["unknown"] for b in totals),
                reserve_usd=str(sum(Decimal(b["reserve_usd"]) for b in totals)))
    return data


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["first"]), "report28.py [first]")
    arms = ["first"] if sys.argv[1:] else ["first","repeat"]
    data = report(arms)
    target = OUT / ("report28-first.json" if len(arms)==1 else "report28.json")
    result = json.dumps(data,ensure_ascii=False,indent=2)+"\n"
    if target.exists():
        require(target.read_text(encoding="utf8")==result,"changed report")
    else:
        target.write_text(result,encoding="utf8",newline="\n")
    print("Known USD",data["known_usd"],"unknown calls",data["unknown_calls"])
    for arm in arms:
        for name,s in data[arm]["results"].items():
            print(arm,name, {k:s[k] for k in ("strict_passed","observed_turns","unexpected_handoff",
                  "extra_question","context_loss","correction_errors","new_field_error","guides_strict")})
