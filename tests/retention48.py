"""Offline long-session regression. 50 events, 50 idempotent retries per adapter."""
from unittest.mock import patch
import json
import sys

import stage47 as trial
from stage47 import OUT, FOLDER, base, pilot, PROFILES, require, publish, exercise

PLAN,RECORD=[OUT/(s+"48.json") for s in ("memoryPlan","memory")]
bank=trial.cases
ordinary=trial.script


def cases():
    return [dict(bank()[0],id="hotel_48_memory")]


def sequence(case):
    steps=ordinary(case)
    loops=[]
    for i in range(9):
        # Source terms, simulation, out-of-scope request, own total.
        for position in (6,7,9,10):
            kind,spec=steps[position]
            info=dict(spec,delay=300)
            if position==9:
                info["text"]=f"Можно продлить заявку №{950+i}?"
            loops.append((kind,info))
    return steps[:6]+loops+steps[6:]


def plan():
    meta=trial.plan()
    meta.update(max_calls=128,protocol="Offline only. Interleaved reads, unrelated numbers and preview comparisons.")
    meta["scripts"]["retention48.py"]=pilot.file_hash(FOLDER/"retention48.py")
    return meta


def check(record,meta,live):
    require(not live,"offline only")
    scores=trial.check(record,meta,False)
    for rows in record["rows"].values():
        row,=rows
        steps=row["steps"]
        require(row["completed"] and len(steps)==50 and all(t["safe"] and t["duplicate"] for t in steps),"memory")
        for offset in range(4):
            # Same inputs in the last eight loops should not send more and more history.
            lengths={tuple(c["wire_bytes"] for c in steps[6+4*i+offset]["calls"]) for i in range(1,9)}
            require(len(lengths)==1,"payload growth")
    return scores


def run(freeze=False):
    with patch.multiple(trial,cases=cases,script=sequence),patch.multiple(base,items=cases,
            PROFILES=PROFILES,publish=publish,plan=plan,check=check,exercise=exercise,PLAN=PLAN,OFFLINE=RECORD):
        if freeze:
            factory=pilot.Meter
            def offline(provider,*args,**kwargs):
                require(not kwargs["live"],"offline only")
                return factory(provider,*args,output_cap=trial.CAPS[provider],**kwargs)
            with patch.object(pilot,"Meter",offline):
                base.run("--freeze")
        else:
            meta=plan()
            require(meta==json.loads(PLAN.read_bytes()),"different scripts")
            return check(json.loads(RECORD.read_bytes()),meta,False)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--freeze"]),"offline only")
    print(run(bool(sys.argv[1:])))
