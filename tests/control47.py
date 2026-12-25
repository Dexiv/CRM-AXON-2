"""Use remaining 0.47 budget to check the repeat prompt and original full journey."""
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch
from zipfile import ZipFile

import release47
import retention47
import stage47 as trial
from stage47 import OUT, FOLDER, base, pilot, require, CAPS

PLAN,OFFLINE,TRIAL=[OUT/(s+"47.json") for s in ("controlPlan","controlOffline","control")]
SNAPSHOT=OUT/"sources-a0383bf8da9d.zip"
REMINDER="Если едут только взрослые, так и напишите. А если с вами дети, сколько им лет?"
PROFILES=dict(trial.PROFILES,hotel="c8d964048189836b889f4777dc1ceb5a9073ae5fe4008bc629d40c82d65d4840")
initial_cases=trial.cases


def history():
    require(sha256(SNAPSHOT.read_bytes()).hexdigest()=="d88fec43c77d70b7617fb56fa8f07b790a36401a7a05bbbf2617f851dd83e89b","archive")
    digest=sha256()
    with ZipFile(SNAPSHOT) as arc:
        for name in sorted(arc.namelist()):
            data=arc.read(name).replace(b"\r\n",b"\n")
            digest.update(name.encode()+b"\0"+sha256(data).digest())
    with patch.object(pilot,"code_hash",return_value=digest.hexdigest()):
        first,log=release47.verify()
        retention47.run()
    require(first["code"]==digest.hexdigest() and first==json.loads((OUT/"release47.json").read_bytes())
            and log==(OUT/"Диалоги-0.47.md").read_text(encoding="utf8"),"history")
    return first


def cases():
    long,_,interleaved,_,_=initial_cases()
    last=interleaved["turns"][-1]
    last.update(missing=["children_ages"],must=["Тогда с 26.12.2026 по 28.12.2026.", REMINDER])
    interleaved["turns"][1].update(missing=["children_ages"],must=["Если с вами будут дети, сколько лет каждому?"])
    return [interleaved,long]


def publish(admin):
    hashes=trial.publish(admin)
    require(hashes==trial.PROFILES,"previous profiles")
    url=pilot.BASE+"/profiles/hotel"
    cfg=admin.get(url).json()["config"]
    cfg["assistant"]["followup_questions"]={"children_ages":REMINDER}
    pilot.post(admin,url,dict(action="save",revision=8,config=cfg))
    pilot.post(admin,url,dict(action="publish",revision=9))
    require(admin.get(url).json()["config"]==cfg,"profile update")
    return dict(hashes,hotel=pilot.digest(cfg))


def plan():
    first=history()
    with patch.object(trial,"cases",cases):
        meta=trial.plan()
    meta.update(max_calls=39,prior=pilot.file_hash(OUT/"release47.json"),
        remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(first["results"][n]["usd"])) for n in base.PANEL},
        protocol="Delivered question after a 40-minute interruption and unchanged 14-event regression.")
    for name in ("control47.py","release47.py","retention47.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


def check(record,meta,live):
    with patch.object(trial,"cases",cases):
        return trial.check(record,meta,live)


def run(mode):
    factory=pilot.Meter
    def meter(provider,*args,**kwargs):
        return factory(provider,*args,output_cap=CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter),patch.multiple(base,items=cases,PROFILES=PROFILES,publish=publish,
            plan=plan,check=check,exercise=trial.exercise,PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--report"],["--live"]),"args")
    run(sys.argv[1] if sys.argv[1:] else "")
