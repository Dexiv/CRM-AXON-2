"""Post-hoc stability check only. Preserve every earlier failure and the same total cap."""
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch

import recheck44 as repeat
from recheck44 import base, pilot, first, OUT, FOLDER, require
from journey44 import intake, scenarios

PLAN, OFFLINE, TRIAL = [OUT/(s+"44.json") for s in ("tracePlan","traceOffline","trace")]


def prior_cases():
    item=next(c for c in scenarios() if c["id"]=="sport_44_class")
    a,b=item["turns"]
    alternate=intake("Разовое занятие, код slot-1. Сколько будет за двоих?",b["facts"],[],
                     ("kind","Разовое занятие"),("session_id","slot-1"),delay=b["delay"])
    return [item,dict(item,id="sport_44_wording",turns=[a,alternate])]


def cases():
    return prior_cases()[1:]


def prior_plan():
    previous=json.loads(repeat.TRIAL.read_bytes())
    locked=json.loads(repeat.PLAN.read_bytes())
    with patch.object(base,"items",scenarios), patch.object(first,"scenarios",scenarios):
        scores=repeat.check(previous,locked,True)
        previous_plan=repeat.plan()
        require(dict(previous_plan,code=locked["code"])==locked,"prior series")
    meta=first.plan()
    for path in ("recheck44.py","visible44.py"):
        meta["scripts"][path]=pilot.file_hash(FOLDER/path)
    meta["scripts"]["diagnose44.py"]=sha256((OUT/"diagnose44-initial.txt").read_bytes()).hexdigest()
    meta.update(prior=pilot.digest(previous),max_calls=24,protocol="Exploratory repeat of the full class journey and one paraphrase.",
                remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(scores[n]["combined_usd"])) for n in scores})
    return meta


def previous_run():
    # An older observer selected the oldest audit event instead of the current
    # one. Keep the failed check visible. Never use those reason codes.
    with patch.object(base,"items",prior_cases), patch.object(first,"scenarios",prior_cases), \
            patch.object(first,"grade",repeat.grade):
        meta=prior_plan()
        require(meta==json.loads((OUT/"diagPlan44.json").read_bytes()),"original diagnostic")
        data=json.loads((OUT/"diagnostic44.json").read_bytes())
        first.check(json.loads((OUT/"diagOffline44.json").read_bytes()),meta,False)
        scores=first.check(data,meta,True)
    for n,rows in data["rows"].items():
        mismatch=[]
        for r in rows:
            turns=[s for s in r["steps"] if s["step"]=="intake"]
            for i,(step,d) in enumerate(zip(turns,r["diagnostics"],strict=True)):
                require((step["mode"]=="waiting")==d["queued"],"queue marker")
                if bool(d["handoff"])!=d["queued"]:
                    mismatch.append([r["id"],i+1])
        scores[n]["invalid_audit_observer"]=True
        scores[n]["queue_discrepancies"]=mismatch
        scores[n]["combined_usd"]=str(Decimal(meta["budget_usd"][n])-Decimal(meta["remaining"][n])
                                       +Decimal(scores[n]["usd"]))
    return data,scores


def plan():
    previous,scores=previous_run()
    meta=first.plan()
    for path in ("recheck44.py","visible44.py","diagnose44.py"):
        meta["scripts"][path]=pilot.file_hash(FOLDER/path)
    meta.update(prior=pilot.digest(previous),max_calls=12,protocol="Fresh class paraphrase with event-bound observer.",
                remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(scores[n]["combined_usd"])) for n in scores})
    return meta


def exercise(case,admin,meter,row):
    log=[]
    seen=set()
    class Observer:
        def get(self,url):
            response=admin.get(url)
            state=response.json()
            payload,=[r["payload"] for r in state["changes"] if r["payload"]["event"] not in seen]
            seen.add(payload["event"])
            require(payload["action"]=="message" and payload["mode"]==state["mode"], "event binding")
            info=payload["interpretation"]
            checks=(info.get("usage") or {}).get("checks",[])
            log.append(dict(reason=info["reason"],intent=info["intent"],attempts=info["attempts"],
                            handoff=payload.get("handoff_reason"),codes=[c["code"] for c in checks],
                            queued=any(m["author"]=="system" and m["body"]=="Запрос в очереди. Ожидаем сотрудника."
                                       for m in state["messages"])))
            return response
    error=first.exercise(case,Observer(),meter,row)
    row["diagnostics"]=log
    return error


def check(record,meta,live):
    with patch.object(first,"scenarios",cases), patch.object(first,"grade",repeat.grade):
        scores=first.check(record,meta,live)
    for n,rows in record["rows"].items():
        for r in rows:
            turns=[s for s in r["steps"] if s["step"]=="intake"]
            for step,d in zip(turns,r["diagnostics"],strict=True):
                require(bool(d["handoff"])==(step["mode"]=="waiting")==d["queued"],"queue state")
        scores[n]["combined_usd"]=str(Decimal(meta["budget_usd"][n])-Decimal(meta["remaining"][n])
                                       +Decimal(scores[n]["usd"]))
    return scores


def run(mode):
    original=pilot.Meter
    def meter(provider,*args,**kwargs):
        return original(provider,*args,output_cap=first.CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter), patch.object(first,"grade",repeat.grade), patch.multiple(
            base,items=cases,plan=plan,check=check,exercise=exercise,
            PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
