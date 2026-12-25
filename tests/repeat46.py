"""Second paired trial. Replay earlier measurements from their own source snapshot."""
import sys
import json
from decimal import Decimal
from unittest.mock import patch
from zipfile import ZipFile
from hashlib import sha256

import stage46 as original
from stage46 import base,pilot,prior,require,OUT,FOLDER,PROFILES,publish,CAPS,exercise

PLAN,OFFLINE,TRIAL=[OUT/(s+"46.json") for s in ("repeatPlan","repeatOffline","repeat")]
ARCHIVE=OUT/"sources-b5d3be9bf2fe.zip"


def archive_check():
    require(sha256(ARCHIVE.read_bytes()).hexdigest()=="e9c0b650f7e348b4c204865804950869fe196ff5e82b7eed183a9715bbc955a3","snapshot")
    old=json.loads(original.PLAN.read_bytes())
    with ZipFile(ARCHIVE) as z:
        digest=sha256()
        for name in sorted(z.namelist()):
            content=z.read(name).replace(b"\r\n",b"\n")
            digest.update(name.encode()+b"\0"+sha256(content).digest())
        require(digest.hexdigest()==old["code"],"prior hash")
    with patch.multiple(base,items=original.cases,PROFILES=PROFILES):
        require(dict(original.plan(),code=old["code"])==old,"prior scripts, bank and profiles")
        original.check(json.loads(original.OFFLINE.read_bytes()),old,False)
        data=json.loads(original.TRIAL.read_bytes())
        return original.check(data,old,True)


initial_cases=original.cases


def cases():
    chosen=[c for c in initial_cases() if c["kind"] in ("long","package") or c["id"]=="hotel_46_break"]
    for c in chosen:
        if c["kind"] in ("long","package"):
            # A fixed arrival asks for the length of the stay.
            c["turns"][0]["missing"]=["check_out"]
    return chosen


def plan():
    history=archive_check()
    meta=original.plan()
    meta.update(prior=pilot.file_hash(original.TRIAL),max_calls=48,
        remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(history[n]["usd"])) for n in base.PANEL},
        protocol="Same hotel messages with an active window, imprecise period or selected package.")
    meta["scripts"]["repeat46.py"]=pilot.file_hash(FOLDER/"repeat46.py")
    return meta


def check(record,meta,live):
    with patch.object(original,"cases",cases):
        return original.check(record,meta,live)


def run(mode):
    original=pilot.Meter
    def meter(provider,*args,**kwargs):
        return original(provider,*args,output_cap=CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter),patch.multiple(base,items=cases,PROFILES=PROFILES,publish=publish,plan=plan,check=check,
            exercise=exercise,PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
