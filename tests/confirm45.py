"""Post-expiry control. No change to grades or budgets of the preceding three runs."""
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch
from zipfile import ZipFile
import final45 as previous
from final45 import base, pilot, first, OUT, FOLDER, require, stage45, grade, exercise

PLAN, OFFLINE, TRIAL=[OUT/(s+"45.json") for s in ("confirmPlan","confirmOffline","confirm")]
ARCHIVE=OUT/"sources-97e3628b36c0.zip"


def cases():
    a,b,c=previous.cases()
    return [a,c]


def history():
    previous.prior()
    require(sha256(ARCHIVE.read_bytes()).hexdigest()=="c7cea0c4141e4ccd79b211f023b333998000d3cf4c822d7b91e53de0158470ed",
            "snapshot")
    path=OUT/"audit45.json"
    require(sha256(path.read_bytes()).hexdigest()=="54a8a41da3c63203f1f0b7b33876f7700f5d93bb068a60144ab17b77baa9ea11",
            "prior measurements")
    with ZipFile(ARCHIVE) as old:
        changed={p for p in old.namelist() if old.read(p).replace(b"\r\n",b"\n")!=
                 (FOLDER.parent/p).read_bytes().replace(b"\r\n",b"\n")}
        require(changed=={"axon/core/model_transport.py","axon/test_repeat45.py"},"unexpected changes")
    return json.loads(path.read_bytes())


def plan():
    old=history()
    meta=stage45.plan()
    for name in ("diagnose44.py","recheck44.py","visible44.py","proof45.py","report45.py","journeys45.py",
                 "release45.py","final45.py","audit45.py","confirm45.py","repetition45.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    meta.update(prior=pilot.digest(old),max_calls=24,protocol="Two formulations after 900 seconds.",
                remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(old["after"][n]["combined_usd"])) for n in base.PANEL})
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
