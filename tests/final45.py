"""One paired control with the remaining budget, after handling verified no-op repetitions."""
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch
from zipfile import ZipFile

from journeys45 import base, pilot, first, OUT, FOLDER, require, stage45, grade, exercise
from journeys45 import cases as original
from journey44 import intake

PLAN, OFFLINE, TRIAL = [OUT/(s+"45.json") for s in ("finalPlan","finalOffline","final")]
ARCHIVE=OUT/"sources-8e63fe3b488a.zip"


def cases():
    correction,lesson,_,_=original()
    variant=original()[1]
    first_turn,second=variant["turns"]
    variant.update(id="sport_45_repeat",turns=[first_turn,
        intake("На двоих, да. Идём разово, нам дали код slot-1. Сколько платить?",
               second["facts"],[],("participants","На двоих"),("kind","разово"),("session_id","slot-1"),delay=900)])
    return [lesson,correction,variant]


def prior():
    require(sha256(ARCHIVE.read_bytes()).hexdigest()=="a893f47e00c12605d84cbd0e7940f4efa263e29fe052439ae709c4c9a25a1213",
            "prior archive")
    path=OUT/"release45.json"
    require(sha256(path.read_bytes()).hexdigest()=="f5f30df1675ade79d838d559e62293588d8c97fc07dc736642ee17ceee6ce2ba",
            "prior summary")
    record=json.loads(path.read_bytes())
    for name,expected in record["logs"].items():
        require(pilot.file_hash(OUT/name)==expected,"prior journal")
    with ZipFile(ARCHIVE) as old:
        diff={n for n in old.namelist() if old.read(n).replace(b"\r\n",b"\n")!=
              (FOLDER.parent/n).read_bytes().replace(b"\r\n",b"\n")}
        require(diff=={"axon/core/"+name+".py" for name in ("proposal","reasoning","model_transport","validation_trace")},
                "change outside verification")
    return record


def plan():
    earlier=prior()
    meta=stage45.plan()
    for name in ("diagnose44.py","recheck44.py","visible44.py","proof45.py","report45.py","journeys45.py",
                 "release45.py","final45.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    meta.update(prior=pilot.digest(earlier),max_calls=36,protocol="Class repeat, delayed hotel correction, class variant.",
                remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(earlier["results"][n]["usd"])) for n in base.PANEL})
    return meta


def check(record,meta,live):
    with patch.object(first,"scenarios",cases), patch.object(first,"grade",grade):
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
    with patch.object(pilot,"Meter",meter), patch.object(first,"grade",grade), patch.multiple(
            base,publish=stage45.publish,PROFILES=stage45.PROFILES,items=cases,plan=plan,check=check,exercise=exercise,
            PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
