"""Offline-only replay on the final lock-check revision. No external providers."""
from hashlib import sha256
from zipfile import ZipFile
from unittest.mock import patch
import json
import subprocess
import sys

import repeat48 as control
import retention48 as memory
from repeat48 import base, pilot, cases, require, OUT, FOLDER, PROFILES

PLAN,RECORD=[OUT/(s+"48.json") for s in ("guardPlan","guardOffline")]
ARCHIVE=OUT/"sources-1389347d6aea.zip"


def snapshot():
    require(sha256(ARCHIVE.read_bytes()).hexdigest()=="d698b8307d2ac73dbdeded4532288190d73b4c2f25e1d3eda2760b03eace232e",
            "control archive")
    with ZipFile(ARCHIVE) as z:
        digest=sha256()
        changed=set()
        for name in sorted(z.namelist()):
            raw=z.read(name).replace(b"\r\n",b"\n")
            digest.update(name.encode()+b"\0"+sha256(raw).digest())
            if (FOLDER.parent/name).read_bytes().replace(b"\r\n",b"\n")!=raw:
                changed.add(name)
        require(changed=={"axon/test_price48.py","axon/followup.py"},"unexpected runtime changes")
        old=z.read("axon/followup.py").replace(b"\r\n",b"\n")
        current=(FOLDER.parent/"axon/followup.py").read_bytes().replace(b"\r\n",b"\n")
        require(current==old.replace(b'"both","budget","discount","preview"):',
                        b'"both", "budget", "discount", "preview", "keep_total"):'),"guard delta")
    return digest.hexdigest()


trial_plan=control.plan
trial_path=control.PLAN


def plan():
    meta=trial_plan()
    frozen=json.loads(trial_path.read_bytes())
    require(frozen==dict(meta,code=snapshot()),"previous control")
    meta["scripts"]["final48.py"]=pilot.file_hash(FOLDER/"final48.py")
    meta["protocol"]="Offline replay of the second series after the additional locked reference check."
    return meta


def run(freeze=False):
    if freeze:
        with patch.multiple(control,plan=plan,PLAN=PLAN,OFFLINE=RECORD):
            control.run("--freeze")
    with patch.multiple(base,items=cases,PROFILES=PROFILES):
        meta=plan()
        require(meta==json.loads(PLAN.read_bytes()),"final code")
        scores=control.check(json.loads(RECORD.read_bytes()),meta,False)
        require(all(r["passed"]==len(cases()) for r in scores.values()),"final replay")
    with patch.multiple(memory,PLAN=OUT/"longPlan48.json",RECORD=OUT/"long48.json"):
        if freeze:
            # Each pilot creates a new local database. Django settings retain the
            # first connection, so run the second pilot in a fresh interpreter.
            subprocess.run([sys.executable,"-B",__file__,"--long"],check=True)
        return scores,memory.run(False)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--long"]),"offline only")
    if sys.argv[1:]==["--long"]:
        with patch.multiple(memory,PLAN=OUT/"longPlan48.json",RECORD=OUT/"long48.json"):
            memory.run(True)
    else:
        print(run(bool(sys.argv[1:])))
