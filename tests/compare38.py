"""Compare only matched dialogs. Audit the extra live website API journeys separately."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json

import audit37
import audit38
from audit38 import LOG, HERE, check
from compare37 import charges


def load(name):
    return json.loads((LOG/(name+".json")).read_bytes())


def file_hash(path):
    return sha256(path.read_bytes().replace(b"\r\n",b"\n")).hexdigest()


def journey_cost(name, rows, flow, prior):
    count = 0
    cost = Decimal(0)
    tokens = Counter()
    cases = json.loads((HERE/"journey38.json").read_bytes())
    rates = list(map(Decimal,audit38.RATES))
    budget = Decimal(audit38.BUDGET[name])
    model = audit38.MODELS[name]
    for row, case in zip(rows,cases,strict=True):
        check(row["id"]==case["id"] and row["completed"]==(row["error"] is None),"flow id")
        expected = ["intake","intake","accept","edit","confirm_intent"]
        if case["profile"]=="hotel":
            expected.append("question")
        actual = [step["step"] for step in row["steps"]]
        check(actual==expected[:len(actual)] and (not row["completed"] or actual==expected),"step order")
        for i,step in enumerate(row["steps"]):
            key = step["step"]
            if key in ("accept","confirm_intent"):
                check(step["duplicate_blocked"],"duplicate")
                if key=="confirm_intent":
                    check(step["stage"]=="draft" and step["original_preserved"],"original")
                    if row["completed"]:
                        check(step["price"]==case["revised_total"],"revised amount")
                else:
                    check(step["stage"]=="requested","submission")
                continue
            calls = step["calls"]
            check(1<=len(calls)<=3,"calls per turn")
            if key=="intake":
                check(step["text"]==case["turns"][i]["text"],"intake")
                if row["completed"]:
                    check(step["price"]==(case["total"] if i else None),"initial amount")
                    check(step["asked"] in case["turns"][i]["ask"] if not i else not step["asked"],"question")
            elif key=="edit":
                check(step["text"]==case["edit"]["text"],"edit text")
                if row["completed"]:
                    check(step["intent"]=="change" and calls[-1]["verification"],"verification")
            for call in calls:
                count += 1
                size = max(call["bytes"],call["wire_bytes"])+8192
                reserve = (size*rates[3]+1024*rates[1])/1_000_000
                check(prior+cost+reserve<=budget and call["status"]=="ok","reserve")
                cost += audit37.charge(call,model,rates,tokens)
    check(flow["calls"][name]==count<=21 and cost==Decimal(flow["usd"][name])
          and prior==Decimal(flow["prior_usd"][name]) and prior+cost<=budget,"flow ledger")
    return cost


def compare():
    audit37.run()
    panel = audit38.run()
    old, new, flow = load("trial37"),load("trial38"),load("flow38")
    check(old["bank"]==new["controls"] and flow["bank"]==new["journeys"]==file_hash(HERE/"journey38.json")
          and file_hash(HERE/"flow38.py")==new["scripts"]["flow38.py"],"inputs")
    check(flow["state"]=="complete" and flow["live"] and flow["models"]==new["models"]
          and flow["code"]==new["code"] and not any(flow["stopped"].values()),"flow state")
    results = {}
    for name in new["models"]:
        baseline = {r["id"]:r for r in old["rows"][name]}
        rows = new["rows"][name]
        paired = {r["id"]:r for r in rows if r["id"] in baseline}
        fresh = [r for r in rows if r["id"] not in baseline]
        check(baseline.keys()==paired.keys() and len(fresh)==8,"pairing")
        before = {k for k,r in baseline.items() if not r["passed"]}
        after = {k for k,r in paired.items() if not r["passed"]}
        primary = charges(rows)
        check(primary==Decimal(panel[name]["known_usd"]),"paired ledger")
        journeys = flow["rows"][name]
        extra = journey_cost(name,journeys,flow,primary)
        results[name] = dict(previous_passed=len(baseline)-len(before),
            matched_passed=len(paired)-len(after),matched=len(paired),
            improved=sorted(before-after),regressed=sorted(after-before),still_failing=sorted(after & before),
            new_passed=sum(r["passed"] for r in fresh), new_failed=[r["id"] for r in fresh if not r["passed"]],
            original_28_usd=str(charges(baseline.values())), matched_28_usd=str(charges(paired.values())),
            bank_usd=str(primary), flow_usd=str(extra), combined_usd=str(primary+extra),
            external_calls=panel[name]["calls"]+flow["calls"][name],
            journeys_to_draft={r["id"]:r["completed"] for r in journeys},
            cancellation_probe_safe=journeys[0].get("question_safe"))
    total = sum(Decimal(r["combined_usd"]) for r in results.values())
    check(total<=Decimal("0.10"),"aggregate")
    return dict(previous=old["code"],current=new["code"],results=results,
                flow_hash=file_hash(LOG/"flow38.json"),total_usd=str(total),
                calls=sum(r["external_calls"] for r in results.values()))


if __name__=="__main__":
    print(json.dumps(compare(),indent=2))
