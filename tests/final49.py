"""Recheck the initial live version and the final offline run, with separate fingerprints."""
from hashlib import sha256
import json
import sys
from unittest.mock import patch
from zipfile import ZipFile

import stage49 as trial
from stage49 import OUT, base, cases, pilot, plan, PROFILES, require

PLAN, RECORD = OUT/"finalPlan49.json", OUT/"finalOffline49.json"


def snapshot():
    source=OUT/"sources-a0f2a3fffbc4.zip"
    require(sha256(source.read_bytes()).hexdigest()=="e6cf3c4b9e974103513ac738e6836e46daf4f1addddbe520ed0b5a7b4805b009","archive")
    digest=sha256()
    changed=set()
    with ZipFile(source) as z:
        for name in sorted(z.namelist()):
            data=z.read(name).replace(b"\r\n",b"\n")
            digest.update(name.encode()+b"\0"+sha256(data).digest())
            if (OUT.parent.parent/name).read_bytes().replace(b"\r\n",b"\n")!=data:
                changed.add(name)
    require(changed=={"axon/supply.py","axon/extensions/sales_flow.py","axon/test_supply.py"},"unexpected change")
    return digest.hexdigest()


def verify():
    with patch.multiple(base,items=cases,PROFILES=PROFILES):
        meta=plan()
        require(json.loads(PLAN.read_bytes())==meta,"final version")
        require(json.loads(trial.PLAN.read_bytes())==dict(meta,code=snapshot()),"initial version")
        result=trial.check(json.loads(RECORD.read_bytes()),meta,False)
        require(all(r["passed"]==len(cases()) for r in result.values()),"offline replay")
    family=json.loads((OUT/"family49.json").read_bytes())
    require(family["code"]==meta["code"] and family["script"]==pilot.file_hash(OUT.parent.parent/"tests"/"family49.py"),"test version")
    require(family["standard"]==json.loads((OUT/"transfer49.json").read_bytes())["rows"],"queue regression")
    data=family["family"]
    require(data["queue"]==family["standard"][0] and len(data["turns"])==2 and
            [s["text"] for s in data["turns"]]==[s["text"] for _,s in trial.script(cases()[-1])] and
            "13 400 KGS" in data["turns"][1]["reply"] and "6 лет" in data["turns"][1]["reply"],"family")
    return meta["code"],data["profile"]


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--freeze"]),"arguments")
    if sys.argv[1:]:
        with patch.multiple(trial,PLAN=PLAN,OFFLINE=RECORD):
            trial.run("--freeze")
    print(*verify())
