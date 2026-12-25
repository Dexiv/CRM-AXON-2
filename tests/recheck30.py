"""One paired diagnostic after inspecting 0.30 failures. Does not overwrite its parent."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

import pilot30 as base
from pilot30 import OUT, PANEL, Observed, audit, frozen, measure, pilot, require, write_new

LOCK = OUT/"plan30-review.json"
TRIAL = OUT/"trial30-review.json"
SUMMARY = OUT/"report30-review.json"
IDS = ("hotel_30_en_absent","hotel_30_en_declines","hotel_28_b","sport_30_staff_priority")
BUDGET = {"openai":"0.016","anthropic":"0.025"}
CAPS = {"openai":1024,"anthropic":2048}


def suite(offline=False):
    index = {c["id"]:c for c in base.suite(offline)}
    return [index[key] for key in IDS]


def plan():
    first = base.report()
    require(first==json.loads(base.SUMMARY.read_bytes()) and first["state"]=="complete","incomplete parent")
    paid = [v["billing"] for v in first["results"].values()]
    require(not any(x["unknown"] for x in paid) and
            sum(Decimal(x["known_usd"])+Decimal(x["reserve_usd"]) for x in paid)
            + sum(map(Decimal,BUDGET.values())) <= Decimal("0.10"),"combined budget")
    bank = suite()
    return dict(base.plan(), ids=list(IDS), cases=pilot.digest(bank), budget=BUDGET,
                allowance=0, parent=pilot.digest(first), script=pilot.file_hash(Path(__file__)),
                max_calls=3*sum(len(c["turns"]) for c in bank),new=0,output_cap=CAPS)


def report():
    meta = json.loads(LOCK.read_bytes())
    require(meta==dict(plan(),code=meta["code"]),"changed checks")
    log = json.loads(TRIAL.read_bytes())
    require(all(log[k]==v for k,v in meta.items()) and log["mode"]=="live"
            and log["state"] in ("complete","stopped")
            and (log["state"]=="stopped")==any(log["stopped"].values()),"incomplete trial")
    bank = suite()
    old = json.loads(base.TRIAL.read_bytes())
    result = dict(code=meta["code"],source=frozen(meta["code"]),log=pilot.file_hash(TRIAL),
                  cases=meta["ids"],results={},previous={})
    for n in PANEL:
        rows = log["rows"][n]
        require(len(rows)==len(bank) or log["stopped"][n],"missing rows")
        index = {r["id"]:r for r in old["rows"][n]}
        for group,raw,settings,cap in (("previous",[index[k] for k in IDS],old,1024),
                                       ("results",rows,meta,CAPS[n])):
            score = audit(n,settings,raw,bank)
            for c in (c for r in raw for t in r["turns"] for c in t["calls"]):
                require(c.get("output_cap",1024)==cap and
                        (c.get("output_tokens") is None or c["output_tokens"]<=cap),"wrong token limit")
            for extra in ("independent_cases","long_return"):
                del score[extra]
            result[group][n] = dict(score,**base.additional(raw))
    if SUMMARY.exists():
        require(json.loads(SUMMARY.read_bytes())==result,"changed report")
    else:
        write_new(SUMMARY,result)


def run(live):
    bank,meta = suite(not live),plan()
    tmp = TRIAL.with_suffix(".tmp")
    if live:
        require(not any(p.exists() for p in (TRIAL,tmp,SUMMARY))
                and json.loads(LOCK.read_bytes())==meta,"changed or used plan")
        frozen(meta["code"])
        keys = base.credentials()
        write_new(TRIAL,dict(meta,state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:Observed(n,keys[n],live=live,max_calls=meta["max_calls"],budget=Decimal(BUDGET[n]),
                         output_cap=CAPS[n]) for n in PANEL}
    rows = {n:[] for n in PANEL}
    with patch.dict(pilot.pilot_expectations.QUESTIONS,base.QUESTIONS), pilot.database() as (admin,profiles,postgres):
        require(profiles==pilot.APPROVED_PROFILES and base.publish(admin)==base.PROFILES,"profile drift")
        for i,case in enumerate(bank):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                m = meters[n]
                if m.stop:
                    continue
                row = measure(case,admin,m)
                rows[n].append(row)
                print(n,case["id"],row["passed"],len(row["turns"]),len(m.calls),m.spent,m.stop,flush=True)
                if live:
                    record = dict(meta,mode="live",state="partial",rows=rows,postgres=postgres,
                                  stopped={k:x.stop for k,x in meters.items()},
                                  time=datetime.now(timezone.utc).isoformat())
                    write_new(tmp,record)
                    os.replace(tmp,TRIAL)
                require(m.stop!="side_effect","unexpected operation")
    require(plan()==meta,"changed inputs")
    if live:
        record["state"] = "stopped" if any(record["stopped"].values()) else "complete"
        write_new(tmp,record)
        os.replace(tmp,TRIAL)
        report()
    else:
        require(all(len(rs)==len(bank) and all(r["passed"] for r in rs) for rs in rows.values()),"offline failed")
        archive = OUT/("sources-"+meta["code"][:12]+".zip")
        root = base.FOLDER.parent
        paths = [root/"manage.py",root/"requirements.txt"]
        for module in ("architecture","axon","tools"):
            paths.extend((root/module).rglob("*.py"))
        if not archive.exists():
            with base.ZipFile(archive,"x",base.ZIP_DEFLATED) as z:
                for path in sorted(paths):
                    z.write(path,path.relative_to(root))
        frozen(meta["code"])
        write_new(LOCK,meta)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"]),"unexpected options")
    if len(sys.argv)==1:
        report()
    else:
        run(sys.argv[1]=="--live")
