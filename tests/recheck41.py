"""Verify the measured first build by digest and run a small disjoint-budget follow-up."""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch

import stage41 as prior
from stage41 import base, OUT, FOLDER, pilot, PANEL, require, scenarios, exercise
from questions41 import ask

PLAN,OFFLINE,TRIAL=[OUT/(s+"41.json") for s in ("recheckPlan","recheckOffline","recheck")]


def read(path):
    return json.loads(path.read_bytes())


def history():
    lock=read(prior.PLAN)
    record=read(prior.TRIAL)
    source=OUT/("sources-"+lock["code"][:12]+".zip")
    require(sha256(source.read_bytes()).hexdigest()=="2956fc31198c96db5f208eecc512a44eab89eb0cb61b3120ebe1193a6f329e36",
            "first version")
    with patch.object(base,"items",scenarios):
        current=prior.plan()
        require(current.keys()==lock.keys() and all(current[k]==lock[k] for k in lock if k!="code"),"changed prior plan")
        before=prior.check(record,lock,True)
    return record, before


def cases():
    available={s["id"]:s for s in scenarios()}
    chosen=["sport_39_transfer","sport_41_correct","sport_41_stop","sport_41_ky_return","hotel_41_difference"]
    rows=[available[n] for n in chosen]
    # This is a different acceptance condition. Do not rescore the old trial.
    rows[-1]["turns"][0].update(must=["5,000 KGS less."],limit=28)
    corrected=deepcopy(available["sport_41_correct"])
    pending=corrected["turns"][0]["text"]
    corrected["id"]="sport_41_new_total"
    corrected["turns"][2]=ask("The single class. Actually, make it 5 people in total.","change","1","en",
        "Participants — 5","recalculate",edit=("participants","5"),expected={"participants":5},previous=pending)
    cautious=deepcopy(available["sport_41_correct"])
    cautious["id"]="sport_41_no_edit"
    cautious["turns"][2]=ask("К разовому. Пока ничего менять не надо, я просто хотел узнать условия.",
                              "keep","","ru","Хорошо",previous=pending)
    return rows+[corrected,cautious]


def plan():
    record,stats=history()
    meta=prior.plan()
    require(meta["code"]!=record["plan"]["code"],"unchanged code")
    meta["scripts"]["recheck41.py"]=pilot.file_hash(FOLDER/"recheck41.py")
    meta.update(prior_hash=pilot.digest(record), prior_code=record["plan"]["code"], max_calls=42,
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
    with patch.multiple(base,items=cases,plan=plan,check=check,exercise=exercise,
                        PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")

