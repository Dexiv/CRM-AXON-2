"""A single four-turn probe for the last two failures. Original caps are cumulative."""
from decimal import Decimal
import sys
from unittest.mock import patch

import recheck43 as previous
from recheck43 import read, base, OUT, FOLDER, PANEL, pilot, require, prior, exercise

PLAN,OFFLINE,TRIAL=[OUT/(s+"43.json") for s in ("finalPlan","finalOffline","final")]


def cases():
    bank={c["id"]:c for c in prior.scenarios()}
    pause=bank["hotel_43_pause"]
    pause["id"]="hotel_43_pause_then_total"
    pause["turns"].append(bank["hotel_43_estimate_selector"]["turns"][-1])
    return [pause]


def history():
    from report43 import verify_build
    saved=read(previous.PLAN)
    verify_build(saved,"d4b3e00ae2432f637696bb5e30b666c59726f568b3bd25bc4d83580dd095be50")
    with patch.object(base,"items",previous.cases):
        require((previous.plan()|{"code":saved["code"]})==saved,"previous plan")
        return previous.check(read(previous.TRIAL),saved,True)


def plan():
    stats=history()
    meta=prior.plan()
    meta.update(max_calls=10, prior_hash=pilot.digest(read(previous.TRIAL)),
        remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(stats[n]["combined_usd"])) for n in PANEL})
    for name in ("final43.py","recheck43.py","report43.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


def check(record,meta,live):
    stats=prior.check(record,meta,live)
    before=history()
    for n in PANEL:
        usd=Decimal(before[n]["combined_usd"])+Decimal(stats[n]["usd"])
        require(usd<=Decimal(meta["budget_usd"][n]),"cumulative limit")
        stats[n]["combined_usd"]=str(usd)
    return stats


def run(mode):
    original=pilot.Meter
    def meter(provider,*args,**kwargs):
        return original(provider,*args,output_cap=prior.CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter),patch.multiple(base,items=cases,plan=plan,check=check,
            exercise=exercise,PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")

