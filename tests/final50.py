"""Offline replay on final code, preserving the source and meters of the first run."""
from hashlib import sha256
import json
from unittest.mock import patch
from zipfile import ZipFile

import stage50 as first
from stage50 import previous, base, OUT, plan, cases, require, PROFILES

PLAN,RECORD=[OUT/(k+"50.json") for k in ("finalPlan","finalOffline")]
SOURCE=OUT/"sources-73d44abe797f.zip"


def snapshot():
    require(sha256(SOURCE.read_bytes()).hexdigest()=="61cfbb24a8af9c03b44beaa25a76355b302d7441e7f0ab19883b059e9c1dc57a","source archive")
    digest=sha256()
    changed=set()
    with ZipFile(SOURCE) as z:
        for name in sorted(z.namelist()):
            data=z.read(name).replace(b"\r\n",b"\n")
            digest.update(name.encode()+b"\0"+sha256(data).digest())
            if (OUT.parent.parent/name).read_bytes().replace(b"\r\n",b"\n")!=data:
                changed.add(name)
    expected={"axon/core/"+n+".py" for n in ("model_transport","reasoning","post_intent","chat_privacy","addressing")}
    require(changed==expected|{"axon/test_quantity50.py","axon/test_service42.py"},"unexpected final changes")
    return digest.hexdigest()


def verify():
    with first.context(),patch.multiple(base,items=cases,PROFILES=PROFILES):
        meta=plan()
        require(json.loads(PLAN.read_bytes())==meta,"final version")
        require(json.loads(first.PLAN.read_bytes())==dict(meta,code=snapshot()),"first version")
        result=previous.check(json.loads(RECORD.read_bytes()),meta,False)
        require(all(r["passed"]==len(cases()) for r in result.values()),"offline replay")
    return meta["code"]


if __name__=="__main__":
    import sys
    require(sys.argv[1:] in ([],["--freeze"]),"arguments")
    if sys.argv[1:]:
        with first.context(),patch.multiple(previous,PLAN=PLAN,OFFLINE=RECORD):
            previous.run("--freeze")
    print(verify())
