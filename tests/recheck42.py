"""Verify the measured first build by digest and run a small disjoint-budget follow-up."""
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch

import stage42 as prior
from evidence42 import validate
from stage40 import PANEL
from stage42 import base, OUT, FOLDER, pilot, require, scenarios, exercise

PLAN,OFFLINE,TRIAL=[OUT/(s+"42.json") for s in ("recheckPlan","recheckOffline","recheck")]


def read(path):
    return json.loads(path.read_bytes())


def history():
    lock=read(prior.PLAN)
    record=read(prior.TRIAL)
    source=OUT/("sources-"+lock["code"][:12]+".zip")
    require(sha256(source.read_bytes()).hexdigest()=="8eacac9dd135e26f80589884156353b4abe5ac5921bc778ebc9f139e27e46556",
            "first version")
    with patch.object(base,"items",scenarios):
        current=prior.plan()
        require(current.keys()==lock.keys() and all(current[k]==lock[k] for k in lock if k!="code"),"changed prior plan")
        before=validate(prior,record,lock,True)
    return record, before


def cases():
    available={s["id"]:s for s in scenarios()}
    chosen=["sport_39_transfer","hotel_41_return","hotel_42_no_edit","hotel_42_yes","sport_42_yes","hotel_42_fee",
            "sport_41_estimate_en"]
    return [available[n] for n in chosen]


def plan():
    record,stats=history()
    meta=prior.plan()
    require(meta["code"]!=record["plan"]["code"],"unchanged code")
    for name in ("recheck42.py", "evidence42.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    meta["caps"]={"openai":1024,"anthropic":2048}
    meta.update(prior_hash=pilot.digest(record), prior_code=record["plan"]["code"], max_calls=36,
                remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(stats[n]["usd"])) for n in PANEL})
    return meta


def check(record,meta,live):
    result=validate(prior,record,meta,live)
    _,first=history()
    for n in PANEL:
        cost=Decimal(first[n]["usd"])+Decimal(result[n]["usd"])
        require(cost<=Decimal(meta["budget_usd"][n]),"cumulative cost")
        result[n]["combined_usd"]=str(cost)
    return result


def run(mode):
    original=pilot.Meter
    def meter(provider,*args,**kwargs):
        cap=2048 if provider=="anthropic" else 1024
        return original(provider,*args,output_cap=cap,**kwargs)
    with patch.object(pilot,"Meter",meter), patch.multiple(base,items=cases,plan=plan,check=check,exercise=exercise,
                        PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")

