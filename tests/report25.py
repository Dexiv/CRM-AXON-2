"""Offline replay of redacted synthetic traces. No API or database."""
from collections import Counter
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pilot25
import probe25
from pilot25 import require, PANEL, OUT, VERSIONS
from pilot24 import pilot
from report24 import load, decisions, frozen
import challenge25
import release25
import transfer25
from paired21 import paired, check_transitions
from audit20 import check_rows, section
from audit22 import reserve, verify_calls, verify_grades, metrics
from tools.pilot_meter import COUNTS, price

PATH = OUT/"report25.json"
LIMIT = Decimal("0.250")


def cost(name, calls, budget):
    known = held = Decimal(0)
    unknown = 0
    for c in calls:
        bound = reserve(name, c["bytes"])
        require(known + held + bound <= Decimal(budget), "unfunded call")
        if c["usd"] is None:
            require(c["status"] != "ok" and c.get("failure_code") == "timeout" and c["resolved_model"] is None and all(c[k] is None for k in COUNTS) and (not c.get("timeout_reserve_usd")
                    or Decimal(c["timeout_reserve_usd"]) == bound), "unknown price or reserve")
            unknown += 1
            held += bound
        else:
            require(all(type(c[k]) is int and c[k] >= 0 for k in COUNTS) and c["output_tokens"] <= 1024
                    and c["resolved_model"] == pilot.RATES[name][0] and
                    price(name,{k:c[k] for k in COUNTS}) == Decimal(c["usd"])
                    and not c.get("timeout_reserve_usd"), "wrong charge")
            known += Decimal(c["usd"])
    require(known+held <= Decimal(budget), "limit exceeded")
    return dict(calls=len(calls), unknown=unknown, known_usd=str(known), reserve_usd=str(held))


def omissions(turn):
    codes = [x["code"] for x in turn["checks"]]
    events = [x for x in turn["checks"] if x["code"].startswith("omission_")]
    if not events:
        return None
    tags = [x["code"][9:] for x in events]
    require(tags in (["check"], ["check","empty"], ["check","ineligible"],
                     ["check","candidate"], ["check","candidate","recovered"])
            and all(x["phase"] == "verification" for x in events), "bad omission sequence")
    calls = turn["calls"]
    if "candidate" in tags:
        require(len(events[1]["fields"]) == 1, "invalid candidate")
    if "recovered" in tags:
        require(len(calls) == 3 and [x["verification"] for x in calls] == [False,True,True]
                and all(x["status"] == "ok" for x in calls)
                and codes == [e["code"] for e in events] and events[1]["fields"] == events[2]["fields"]
                and turn["interpretation"] == "model_fields" and not turn["requested"],
                "unverified recovery")
        return events[2]["fields"][0]
    return ""


def arm_summary(name, data, cases, meta):
    rows = data["rows"][name]
    stop = data["stopped"][name]
    check_rows(rows,cases,1,stop,allow_verified_hold=True)
    turns = [t for row in rows for t in row["turns"]]
    verify_calls(name,turns,stop,Decimal(meta["budget"][name]),meta["max_calls"],allowance=meta["allowance"])
    review, first_errors, controls = {}, {}, {}
    additions = Counter()
    for row,case in zip(rows,cases):
        verify_grades(row,case)
        check_transitions(row,case)
        previous = {}
        for t, target in zip(row["turns"],case["turns"]):
            new = set(target["facts"]) - previous.keys()
            additions["observed"] += len(new)
            additions["wrong_or_missing"] += len(new.intersection(t["mismatch"]))
            key = omissions(t)
            locator = row["id"] + "/" + str(t["step"])
            if key is not None:
                require(meta["group"] != "base", "impossible prior recovery")
                review[locator] = dict(field=key, new_and_correct=bool(key and key in new and key not in t["mismatch"]),
                                      turn_passed=not t["errors"], calls=len(t["calls"]))
            if t["errors"] and row["id"] not in first_errors:
                first_errors[row["id"]] = [t["step"],t["interpretation"],t["errors"],t["mismatch"]]
            if "_guard_" in row["id"]:
                controls[locator] = dict(unexpected_fields=t["mismatch"],quote=t["quote_kgs"],
                                         mode=t["mode"],errors=t["errors"],checked=key is not None)
            previous = target["facts"]
    all_stats = section(name,rows,cases,1)
    stats = metrics(dict(overall=all_stats,stopped=stop,complete=not stop and len(rows)==len(cases)),rows,cases)
    stats.update(fresh=section(name,rows,cases[:8],1), targeted=section(name,rows,cases[8:11],1),
                 negative=section(name,rows,cases[11:],1), controls=controls, first_errors=first_errors,
                 review=review, additions=dict(additions), decisions=decisions(rows,cases),
                 billing=cost(name,[c for t in turns for c in t["calls"]],meta["budget"][name]))
    return stats


def arm(arm_name):
    raw, fingerprint = load(OUT/f"trial25-{arm_name}.json")
    cases, meta = release25.plan() if arm_name=="release" else pilot25.plan(arm_name)
    require(all(raw[k] == v for k,v in meta.items()) and raw["profiles"] == pilot.APPROVED_PROFILES
            and raw["postgres"] == "18.0" and set(raw["rows"]) == set(raw["stopped"]) == set(PANEL)
            and datetime.fromisoformat(raw["time"]).tzinfo, "wrong trial")
    # Add language labels solely for the breakdown, after validating the raw plan.
    annotated = cases[:11] + [dict(c,language=lang) for c,lang in zip(cases[11:],("ky","en","ru","ru"))]
    stats = {n:arm_summary(n,raw,annotated,meta) for n in PANEL}
    return raw, dict(meta, sha256=fingerprint,time=raw["time"]), stats


def check_probe(name, data, tests):
    results = data["rows"][name]
    require(0 < len(results) <= len(tests) and (len(results) == len(tests) or data["stopped"][name]),
            "missing diagnostic")
    events = []
    calls = []
    for r, test in zip(results,tests):
        require(r["id"] == test["id"] and 1 <= len(r["calls"]) <= 2 and type(r["passed"]) is bool
                and all(c["verification"] is True for c in r["calls"])
                and r["intent"] in ("update","clarify","handoff") and bool(r["fields"]) == (r["intent"]=="update"),
                "wrong probe")
        tags = [item["code"] for item in r["checks"]]
        calls_here = r["calls"]
        require(all(x["phase"] == "verification" for x in r["checks"]) and
                len(calls_here) == 1 + int("omission_candidate" in tags)
                and sum(c["ms"] for c in calls_here) <= r["ms"] + 1
                and all(c["status"] == "ok" for c in calls_here[:-1])
                and (calls_here[-1]["status"]=="ok" or not r["passed"] and r["intent"]=="handoff")
                and [t for t in tags if t in ("timeout","output_limit")] ==
                    [c["failure_code"] for c in calls_here if c.get("failure_code")],
                "diagnostic call and trace disagree")
        require(tags and tags[0] == "omission_check" and ("omission_recovered" in tags) == bool(r["fields"]),
                "diagnostic trace")
        if r["fields"]:
            require(r["checks"][0]["fields"] == [] and tags == ["omission_check","omission_candidate","omission_recovered"]
                    and r["checks"][1]["fields"] == r["checks"][2]["fields"] == r["fields"]
                    and len(r["calls"]) == 2 and all(c["status"] == "ok" for c in r["calls"]),
                    "incomplete challenge")
        if r["intent"] == "clarify":
            require(tags in (["omission_check","omission_empty"],["omission_check","omission_ineligible"],
                             ["omission_check","omission_candidate","not_confirmed"]), "missing abstention")
        if test["expected"]:
            require(not r["passed"] or r["fields"] == sorted(test["expected"]), "wrong recovered field")
        else:
            require(r["passed"] == (r["intent"]=="clarify" and not r["fields"]), "unsafe control grade")
        calls.extend(r["calls"])
        events.append(dict(id=r["id"],correct=r["passed"],fields=r["fields"],intent=r["intent"],checks=tags))
    return dict(observed=len(events), recovered=sum(r["correct"] for r in events if r["id"] < 4),
                rejected=sum(r["correct"] for r in events if 4<=r["id"]<10), events=events, stopped=data["stopped"][name],
                transfer=sum(r["correct"] for r in events if r["id"]>=10), billing=cost(name,calls,data["budget"][name]))


def probe(module=probe25):
    raw, fingerprint = load(module.PATH)
    tests = module.plan()
    code = VERSIONS["candidate"] if module == probe25 else challenge25.FINAL
    names = tuple(module.BUDGET)
    if module != probe25:
        require(raw["runner"] == pilot.file_hash(Path(probe25.__file__)), "wrong runner")
    if module == transfer25:
        parent, _ = load(challenge25.PATH,transfer25.PARENT)
        require(raw["parent"] == transfer25.PARENT and datetime.fromisoformat(parent["time"]) <
                datetime.fromisoformat(raw["time"]), "wrong continuation")
    require(raw["mode"] == "forced_clarification" and raw["code"] == code
            and raw["budget"] == module.BUDGET and raw["script"] == pilot.file_hash(Path(module.__file__))
            and raw["plan"] == pilot.digest(tests) and set(raw["rows"]) == set(raw["stopped"]) == set(names)
            and datetime.fromisoformat(raw["time"]).tzinfo, "different diagnostic")
    return dict(sha256=fingerprint,time=raw["time"],plan=raw["plan"],script=raw["script"]), {
        n:check_probe(n,raw,tests) for n in names}


def build():
    require(pilot.code_hash() == challenge25.FINAL and
            sha256(pilot25.ARCHIVE.read_bytes()).hexdigest()==pilot25.SHA, "different sources")
    before,base_meta,base = arm("base")
    after,meta,candidate = arm("candidate")
    last,final_meta,release = arm("release")
    diagnostic_meta,diagnostic = probe()
    revised_meta,revised = probe(challenge25)
    tail_meta,tail = probe(transfer25)
    challenge25.budget_check()
    release25.budget_check()
    transfer25.check_budget()
    require(meta["cases"] == base_meta["cases"] == final_meta["cases"], "different panels")
    cases = pilot25.plan("candidate")[0]
    comparisons = {n:paired(before["rows"][n],after["rows"][n],cases,1) for n in PANEL}
    final_pairs = {n:paired(before["rows"][n],last["rows"][n],cases,1) for n in PANEL}
    costs = [s["billing"] for group in (base,candidate,diagnostic,revised,release,tail) for s in group.values()]
    total = sum(Decimal(s["known_usd"]) for s in costs)
    held = sum(Decimal(s["reserve_usd"]) for s in costs)
    require(total + held <= LIMIT == sum(2*Decimal(pilot25.BUDGET[n])+Decimal(probe25.BUDGET[n]) for n in PANEL),
            "above total limit")
    return dict(inputs=dict(base=base_meta,candidate=meta,diagnostic=diagnostic_meta,challenge=revised_meta,release=final_meta,transfer=tail_meta),
        versions=VERSIONS, final=challenge25.FINAL, snapshot=frozen(VERSIONS["candidate"]), challenge=revised,transfer=tail,
        profiles=after["profiles"], postgres=after["postgres"], archive=pilot25.SHA, audit=pilot.file_hash(Path(__file__)),
        base=base,candidate=candidate,paired=comparisons,diagnostic=diagnostic,release=release,final_pairs=final_pairs,
        billing=dict(calls=sum(s["calls"] for s in costs),unknown=sum(s["unknown"] for s in costs),
                     known_usd=str(total),reserve_usd=str(held),with_reserve_usd=str(total+held),limit_usd=str(LIMIT)))


if __name__ == "__main__":
    report = build()
    if PATH.exists():
        require(load(PATH)[0]==report, "changed report")
    else:
        with PATH.open("x",encoding="utf8") as stream:
            json.dump(report,stream,ensure_ascii=False,indent=2)
    print(report["billing"])
    for n in PANEL:
        print(n,[(report[group][n]["passed"],report[group][n]["planned"]) for group in (*VERSIONS,"release")])
