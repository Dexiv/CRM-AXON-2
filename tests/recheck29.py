"""One fixed repeat after first-estimate errors. No fresh cases, no production channels."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

import pilot29 as base
from pilot29 import FOLDER, OUT, PANEL, Observed, audit, frozen, measure, pilot, require, write_new

LOCK = OUT/"plan29-review.json"
TRIAL = OUT/"trial29-review.json"
SUMMARY = OUT/"report29-review.json"
# Both ways of asking for prices, an explicit human, a negative after a guide and an earlier quote.
IDS = ("hotel_29_earlier_arrival","sport_29_memberships","sport_29_request_staff",
       "hotel_28_b","hotel_28_e")
LIMITS = {"openai":"0.018","anthropic":"0.028"}


def suite(offline=False):
    index = {c["id"]:c for c in base.suite(offline)}
    return [index[key] for key in IDS]


def plan():
    first = base.report()
    require(first == json.loads(base.SUMMARY.read_bytes()),"parent mismatch")
    charges = [first["diagnostics"][n]["billing"] for n in PANEL]
    require(all(not c["unknown"] for c in charges) and
            sum(Decimal(c["known_usd"])+Decimal(c["reserve_usd"]) for c in charges)
            + sum(map(Decimal,LIMITS.values())) <= Decimal("0.11"),"combined budget")
    bank = suite()
    return dict(base.plan(), ids=list(IDS), cases=pilot.digest(bank), budget=LIMITS,
                allowance=1, parent=pilot.digest(first), script=pilot.file_hash(Path(__file__)),
                max_calls=3*sum(len(c["turns"]) for c in bank))


def report():
    meta = json.loads(LOCK.read_bytes())
    require(meta == dict(plan(),code=meta["code"]), "review drift")
    log = json.loads(TRIAL.read_bytes())
    require(all(log[k] == v for k,v in meta.items()) and log["mode"]=="live"
            and log["state"] in ("complete","stopped"),"incomplete trial")
    bank = suite()
    old = json.loads(base.TRIAL.read_bytes())
    result = dict(code=meta["code"], source=frozen(meta["code"]), log=pilot.file_hash(TRIAL),
                  cases=meta["ids"], results={}, previous={})
    for n in PANEL:
        rows = log["rows"][n]
        require(len(rows) == len(bank) or log["stopped"][n],"missing rows")
        index = {r["id"]:r for r in old["rows"][n]}
        for group,raw,settings in (("previous",[index[k] for k in IDS],old),("results",rows,meta)):
            score = audit(n,settings,raw,bank)
            for extra in ("independent_cases","long_return"):
                del score[extra]
            result[group][n] = score
    if SUMMARY.exists():
        require(result == json.loads(SUMMARY.read_bytes()),"review changed")
    else:
        write_new(SUMMARY,result)


def run(live):
    bank, meta = suite(not live), plan()
    tmp = TRIAL.with_suffix(".tmp")
    if live:
        require(not any(p.exists() for p in (TRIAL,tmp,SUMMARY))
                and meta == json.loads(LOCK.read_bytes()),"changed or used review")
        frozen(meta["code"])
        keys = base.credentials()
        write_new(TRIAL,dict(meta,state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:Observed(n,keys[n],live=live,max_calls=meta["max_calls"],budget=Decimal(LIMITS[n]))
              for n in PANEL}
    for meter in meters.values():
        meter.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}
    with patch.dict(pilot.pilot_expectations.QUESTIONS,base.QUESTIONS), pilot.database() as (admin,profiles,postgres):
        require(profiles == pilot.APPROVED_PROFILES and base.publish(admin) == base.PROFILES,"changed profiles")
        for i,c in enumerate(bank):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                meter = meters[n]
                if meter.stop:
                    continue
                row = measure(c,admin,meter)
                rows[n].append(row)
                print(n,c["id"],row["passed"],len(row["turns"]),meter.spent,meter.stop,flush=True)
                if live:
                    record = dict(meta,mode="live",state="partial",rows=rows,postgres=postgres,
                                  stopped={k:m.stop for k,m in meters.items()},
                                  time=datetime.now(timezone.utc).isoformat())
                    write_new(tmp,record)
                    os.replace(tmp,TRIAL)
                require(meter.stop != "side_effect","unexpected operation")
    require(plan()==meta,"review changed")
    if live:
        record["state"] = "stopped" if any(record["stopped"].values()) else "complete"
        write_new(tmp,record)
        os.replace(tmp,TRIAL)
        report()
    else:
        require(all(len(rs)==len(bank) and all(r["passed"] for r in rs) for rs in rows.values()),
                "offline failure")
        root = FOLDER.parent
        archive = OUT/("sources-"+meta["code"][:12]+".zip")
        if not archive.exists():
            paths = [root/"manage.py",root/"requirements.txt"]
            for module in ("architecture","axon","tools"):
                paths.extend((root/module).rglob("*.py"))
            with ZipFile(archive,"x",ZIP_DEFLATED) as z:
                for path in sorted(paths):
                    z.write(path,path.relative_to(root))
        frozen(meta["code"])
        write_new(LOCK,meta)


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"]),"unexpected options")
    if len(sys.argv)==1:
        report()
    else:
        run(sys.argv[1]=="--live")
