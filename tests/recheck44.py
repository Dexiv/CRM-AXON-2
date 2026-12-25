"""Repeat all six journeys after copy and scope fixes, using the unspent budget only."""
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch

import stage44 as first
from stage44 import base, pilot, FOLDER, OUT, scenarios, require
from visible44 import visible


PLAN, OFFLINE, TRIAL = [OUT/(s+"44.json") for s in ("repeatPlan","repeatOffline","recheck")]
original_grade = first.grade


def history():
    meta=json.loads(first.PLAN.read_bytes())
    record=json.loads(first.TRIAL.read_bytes())
    source=OUT/("sources-"+meta["code"][:12]+".zip")
    require(sha256(source.read_bytes()).hexdigest()=="4eb619097a51e0b89b35f32161bd79f8c5765918073b3373c03ebfdb1d3688f9",
            "first source")
    with patch.object(base,"items",scenarios), patch.object(first,"grade",original_grade):
        active=first.plan()
        require(dict(active,code=meta["code"])==meta and meta["bank"]==pilot.digest(scenarios()),"first plan")
        first.check(json.loads(first.OFFLINE.read_bytes()),meta,False)
        result=first.check(record,meta,True)
    return record,result


def plan():
    record,stats=history()
    meta=first.plan()
    for name in ("recheck44.py","visible44.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    meta.update(prior=pilot.digest(record), prior_code=record["plan"]["code"],
                protocol="All six repeated. Verify displayed numbers, scope rejection, consent and date formatting.",
                remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(stats[n]["usd"])) for n in base.PANEL})
    return meta


def grade(case,step,spec):
    # Compare the newly localized date against the original ISO field.
    normalized=step
    if step["step"]=="edit" and case["profile"]=="hotel" and case["new"]:
        iso=next(iter(case["patch"].values()))
        label=date.fromisoformat(iso).strftime("%d.%m.%Y")
        normalized=dict(step,reply=step["reply"].replace(label,iso))
    return original_grade(case,normalized,spec) or (None if visible(case,step,revised=True) else "display")


def check(record,meta,live):
    with patch.object(first,"grade",grade):
        result=first.check(record,meta,live)
    _,prior=history()
    for name in base.PANEL:
        cost=Decimal(result[name]["usd"])+Decimal(prior[name]["usd"])
        require(cost<=Decimal(meta["budget_usd"][name]),"combined cost")
        result[name]["combined_usd"]=str(cost)
    return result


def run(mode):
    original=pilot.Meter
    def meter(provider,*args,**kwargs):
        return original(provider,*args,output_cap=first.CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter), patch.object(first,"grade",grade), patch.multiple(
            base,items=scenarios,plan=plan,check=check,exercise=first.exercise,
            PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
