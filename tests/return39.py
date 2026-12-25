"""One follow-up round after the frozen 0.39 trial. Separate outcomes, same combined cap."""
from decimal import Decimal
from functools import partial
import json
import os
import subprocess
import sys
from unittest.mock import patch

import check_flow39
import compare39
from flow39 import (BUDGET, FOLDER, OUT, PANEL, PROFILES, bank, credentials,
                    dialogue, pilot, publish, require, write_new)

PLAN = OUT/"returnPlan39.json"
TRIAL = OUT/"return39.json"
OFFLINE = OUT/"returnOffline39.json"


def items():
    hotel,sport = bank()[7:9]
    return [sport, hotel,
            dict(sport,id="sport_39_transfer",
                 pending="One of my two requests needs one more participant. Please add one.",
                 text="А по абонементу у каждого сколько занятий выходит?",
                 **{"return":"К разовому занятию, пожалуйста."},
                 patch={"participants":3},edit=["participants","+1N"]),
            dict(hotel,id="hotel_39_transfer",
                 pending="По одной из поездок прошу продлить проживание на одну ночь.",
                 text="Минутку, какая сумма была по заявке №2?",
                 ref="total:2",contains="15000.00 KGS",
                 **{"return":"The stay ending March 7."},
                 target=1,patch={"check_out":"2027-03-08"},edit=["check_out","+1D"])]


def plan():
    first = compare39.compare()
    require(json.loads((OUT/"compare39.json").read_bytes())==first, "earlier trial drift")
    budget = {k:str(Decimal(BUDGET[k])-Decimal(v["combined_usd"])) for k,v in first["journeys"].items()}
    return dict(code=pilot.code_hash(), baseline=pilot.digest(first), bank=pilot.digest(items()),
                models=first["models"], profiles=PROFILES, remaining=budget,
                limits=BUDGET, max_calls=36, rates={n:list(pilot.RATES[n]) for n in PANEL},
                order=[s["id"] for s in items()],
                scripts={p:pilot.file_hash(FOLDER/p) for p in ("return39.py","flow39.py","check_flow39.py")})


def check(record,meta,live):
    require(record["state"]=="complete" and record["live"] is live and record["plan"]==meta,"plan")
    result = {}
    for name in PANEL:
        rows = record["rows"][name]
        reference = json.loads(OFFLINE.read_bytes())["rows"][name] if live else rows
        for case,row,expected in zip(items(),rows,reference,strict=True):
            check_flow39.review(case,row,expected,None)
        calls = [c for row in rows for step in row["steps"] for c in step["calls"]]
        before = Decimal(BUDGET[name])-Decimal(meta["remaining"][name])
        cost = check_flow39.ledger(dict(meta,budget_usd=BUDGET),name,calls,live,before)
        require(len(calls)<=meta["max_calls"] and cost==Decimal(record["spent"][name]),"charge")
        result[name] = dict(passed=sum(r["completed"] for r in rows), calls=len(calls),
                            cost=str(cost),combined=str(before+cost),
                            failures=[r["id"] for r in rows if not r["completed"]])
    return result


def run(mode):
    meta = plan()
    live = mode=="--live"
    if mode=="--report":
        require(json.loads(PLAN.read_bytes())==meta,"different version")
        print(check(json.loads(TRIAL.read_bytes()),meta,True))
        return
    if live:
        require(not TRIAL.exists() and json.loads(PLAN.read_bytes())==meta,"used or changed")
        require(all(r["passed"]==4 for r in check(json.loads(OFFLINE.read_bytes()),meta,False).values()),"offline")
        keys = credentials()
        require(keys["openai"].startswith("sk-"+"proj-") and keys["anthropic"].startswith("sk-ant-"),"slots")
        write_new(TRIAL,{"state":"started"})
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:pilot.Meter(n,keys[n],live=live,max_calls=meta["max_calls"],
                            budget=Decimal(meta["remaining"][n])) for n in PANEL}
    rows = {n:[] for n in PANEL}

    def save(state):
        record = dict(rows=rows,state=state,live=live,plan=meta,
                      spent={k:str(m.spent) for k,m in meters.items()})
        if live:
            tmp=TRIAL.with_suffix(".tmp")
            write_new(tmp,record)
            os.replace(tmp,TRIAL)
        return record

    with patch("tools.local.subprocess.run",partial(subprocess.run,stdout=sys.stderr)), \
            pilot.database() as (admin,initial,postgres):
        require(initial==pilot.APPROVED_PROFILES and publish(admin)==PROFILES,"profiles")
        with patch.dict(os.environ,AXON_AFTERCARE_ORGS=os.environ["AXON_MODEL_ORGS"]):
            for i,case in enumerate(items()):
                for n in pilot.provider_order(meters,i,0,"trial20"):
                    meter = meters[n]
                    row = dict(id=case["id"],steps=[],completed=False)
                    rows[n].append(row)
                    with patch("django.utils.timezone.now",new=pilot.DialogueClock()), \
                            patch.dict(os.environ,AXON_OPENAI_MODEL=meter.model,AXON_OPENAI_API_KEY="pilot-only"):
                        try:
                            row["error"] = dialogue(case,admin,meter,row)
                            row["completed"] = row["error"] is None
                        finally:
                            save("partial")
                    print(n,row["id"],row["error"],len(meter.calls),flush=True)
    require(plan()==meta and not any(m.stop for m in meters.values()),"changed or incomplete")
    for n,m in meters.items():
        require(m.calls==[c for r in rows[n] for t in r["steps"] for c in t["calls"]],"meter drift")
    record=save("complete")
    result=check(record,meta,live)
    print(result)
    if mode=="--freeze":
        require(all(r["passed"]==4 for r in result.values()),"offline failure")
        write_new(OFFLINE,record)
        write_new(PLAN,meta)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--report"],["--freeze"],["--live"]),"arguments")
    run(sys.argv[1] if len(sys.argv)>1 else "")

