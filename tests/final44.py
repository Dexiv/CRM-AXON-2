"""One predeclared API control after updating the shared extraction instruction."""
from decimal import Decimal
from hashlib import sha256
import json
import sys
from unittest.mock import patch
from zipfile import ZipFile

from diagnose44 import OUT, FOLDER, base, pilot, repeat, first, exercise, cases, require

PLAN, OFFLINE, TRIAL = [OUT/(s+"44.json") for s in ("finalPlan","finalOffline","final")]
ARCHIVE = OUT/"sources-5280f0a39959.zip"


def prior():
    require(sha256(ARCHIVE.read_bytes()).hexdigest()=="e781b7efd84fcc976e1dc82f764c7d6a11bb41954e6a89c276bc63ebdfe89311",
            "prior snapshot")
    data=json.loads((OUT/"report44.json").read_bytes())
    with ZipFile(ARCHIVE) as old:
        def read(n):
            return old.read(n).replace(b"\r\n",b"\n")
        names=[n for n in old.namelist() if n in ("manage.py","requirements.txt")
               or n.endswith(".py") and n.startswith(("axon/","tools/","architecture/"))]
        diff=[n for n in names if read(n)!=(FOLDER.parent/n).read_bytes().replace(b"\r\n",b"\n")]
        require(diff==["axon/core/model_transport.py"],"unexpected changes")
    for key,filename in (("first","trial"),("repeat","recheck"),("diagnostic","diagnostic"),("trace","trace")):
        record=json.loads((OUT/(filename+"44.json")).read_bytes())
        require(pilot.digest(record)==data["runs"][key]["hash"],"prior measurements")
    return data


def plan():
    summary=prior()
    meta=first.plan()
    for name in ("visible44.py","recheck44.py","diagnose44.py","final44.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    remaining={}
    for n in base.PANEL:
        spent=sum(Decimal(r["scores"][n]["usd"]) for r in summary["runs"].values())
        remaining[n]=str(Decimal(meta["budget_usd"][n])-spent)
    meta.update(protocol="Same class paraphrase with the new shared prompt, no value voting.",
                remaining=remaining,prior=pilot.digest(summary),max_calls=12)
    return meta


def check(record,meta,live):
    from diagnose44 import check as validate
    return validate(record,meta,live)


def run(mode):
    original=pilot.Meter
    def meter(provider,*args,**kwargs):
        return original(provider,*args,output_cap=first.CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter), patch.object(first,"grade",repeat.grade), patch.multiple(
            base,items=cases,plan=plan,check=check,exercise=exercise,
            PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
