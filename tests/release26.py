"""Re-run the new panel after restoring history on explicit selection.
By default only exercise scripted controls, also replay the earlier panels.
"""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import getpass, GetPassWarning
import json
from pathlib import Path
import sys
import warnings



import pilot26
import recheck26
from pilot26 import ROOT, OUT, PANEL, pilot, measure, require, PROFILES, publish

CODE = "8168926f939939280f236eccb2a2ce2e9ec662bd9268b12318d0a03ec1cd77d5"
BUDGET = {"openai":"0.024","anthropic":"0.040"}


def plan(offline=False, arm="release"):
    if arm=="release":
        cases, meta = pilot26.plan("fresh",offline)
    else:
        require(offline and arm in ("reference","recheck"),"release panel only")
        cases, meta = recheck26.plan(True) if arm=="recheck" else pilot26.plan(arm,True)
    return cases,dict(meta,code=CODE, group=arm, budget=BUDGET, prior_script=meta["script"],
                      script=pilot.file_hash(Path(__file__)))


def remaining():
    from report26 import arm
    paid = [arm(group)[2] for group in ("fresh","reference","recheck")]
    old = sum(Decimal(data["billing"][k]) for panel in paid for data in panel.values()
              for k in ("known_usd","reserve_usd"))
    require(old+sum(map(Decimal,BUDGET.values()))<=Decimal("0.250"),"insufficient allowance")


def run(arm, live):
    root = ROOT
    cases, meta = plan(not live,arm)
    require(pilot.ROOT == root and pilot.code_hash() == meta["code"], "wrong sources")
    target = OUT / ("trial26-" + arm + ".json")
    if live:
        remaining()
        require(not target.exists() and sys.stdin.isatty(), "new run and secure terminal required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            keys = {n:getpass(n + " API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "bad keys")
    else:
        keys = dict.fromkeys(PANEL, "offline")
    meters = {n:pilot.Meter(n,k,live=live,max_calls=meta["max_calls"],budget=Decimal(meta["budget"][n]))
              for n,k in keys.items()}
    for m in meters.values():
        m.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}
    with pilot.database() as (admin,profiles,postgres):
        require(profiles == pilot.APPROVED_PROFILES, "changed profile")
        profiles = publish(admin)
        require(profiles == PROFILES, "unverified publication")
        for i, case in enumerate(cases):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                if not meters[n].stop:
                    rows[n].append(measure(case,admin,meters[n]))
                    require(meters[n].stop != "side_effect", "unexpected side effect")
    require(pilot.code_hash() == meta["code"] and plan(not live,arm)[1] == meta, "changed run")
    if live:
        with target.open("x",encoding="utf8") as stream:
            json.dump(dict(meta, profiles=profiles, postgres=postgres, rows=rows,
                stopped={n:m.stop for n,m in meters.items()}, time=datetime.now(timezone.utc).isoformat()),
                stream,ensure_ascii=False,indent=2)
    for n,m in meters.items():
        failed = [r["id"] for r in rows[n] if not r["passed"]]
        print(n,len(rows[n]),len(m.calls),m.spent,m.stop,failed)
        if not live:
            for row in rows[n]:
                if not row["passed"]:
                    print(str(row)[-1900:])
            require(len(rows[n]) == len(cases) and not failed, "rehearsal failed")



if __name__ == "__main__":
    require(sys.argv[1:] in ([],["reference"],["recheck"],["--live"]),
            "usage: release26.py [reference|recheck|--live]")
    live = sys.argv[1:]==["--live"]
    run("release" if live or not sys.argv[1:] else sys.argv[1], live)
