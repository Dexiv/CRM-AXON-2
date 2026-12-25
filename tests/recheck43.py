"""Verify the measured first build by digest and run a small disjoint-budget follow-up."""
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch

import stage43 as prior
from zipfile import ZipFile
from stage40 import PANEL
from stage43 import base, OUT, FOLDER, pilot, require, scenarios, exercise

PLAN,OFFLINE,TRIAL=[OUT/(s+"43.json") for s in ("recheckPlan","recheckOffline","recheck")]


def read(path):
    return json.loads(path.read_bytes())


def history():
    lock=read(prior.PLAN)
    record=read(prior.TRIAL)
    source=OUT/("sources-"+lock["code"][:12]+".zip")
    require(sha256(source.read_bytes()).hexdigest()=="bd4fa8070d0e709df1f1840782a6dad6a030f2c6ddb4ef247c9fa54e8dfa5b73",
            "first version")
    with patch.object(base,"items",scenarios):
        current=prior.plan()
        with ZipFile(source) as frozen:
            script=frozen.read("tests/stage43.py").replace(b"\r\n", b"\n")
            current["scripts"]["stage43.py"]=sha256(script).hexdigest()
        require(current.keys()==lock.keys() and all(current[k]==lock[k] for k in lock if k!="code"),"changed prior plan")
        before=prior.check(record,lock,True)
    return record, before


def cases():
    available={s["id"]:s for s in scenarios()}
    chosen=["hotel_43_ky_decline","sport_43_withdraw","hotel_43_estimate_selector",
            "sport_43_price_then_edit","hotel_43_pause","sport_43_two_pauses","sport_41_estimate_en"]
    quote=available["hotel_43_estimate_selector"]["turns"]
    quote[0]["forecast"]=True
    quote[1]["estimate_context"]=True
    edit=available["sport_43_price_then_edit"]["turns"]
    edit[1]["must"]=(*edit[1]["must"],"draft")
    edit[2]["must"]=(*edit[2]["must"],"өзгөртпөйбүз")
    return [available[n] for n in chosen]


def plan():
    record,stats=history()
    meta=prior.plan()
    require(meta["code"]!=record["plan"]["code"],"unchanged code")
    for name in ("recheck43.py", "evidence42.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    meta["caps"]={"openai":1024,"anthropic":2048}
    meta.update(prior_hash=pilot.digest(record), prior_code=record["plan"]["code"], max_calls=46,
                remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(stats[n]["usd"])) for n in PANEL})
    return meta


def check(record,meta,live):
    result=prior.check(record,meta,live)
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

