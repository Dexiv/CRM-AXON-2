"""Replay the entire frozen live panel after reviewing the omission instructions."""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import getpass, GetPassWarning
import json
from pathlib import Path
import sys
import warnings

import pilot25
import challenge25
from pilot25 import OUT, PANEL, ROOT, require
from pilot24 import measure, pilot


def plan(offline=False):
    cases, meta = pilot25.plan("candidate", offline)
    return cases, dict(meta, group="release",code=challenge25.FINAL,prior_runner=meta["script"],
                       script=pilot.file_hash(Path(__file__)))


def budget_check():
    import report25
    existing = [report25.arm(n)[2] for n in pilot25.VERSIONS] + [report25.probe()[1]]
    prior = sum(Decimal(v["billing"]["known_usd"]) + Decimal(v["billing"]["reserve_usd"])
                for group in existing for v in group.values())
    require(prior+sum(map(Decimal,challenge25.BUDGET.values()))+
            sum(map(Decimal,pilot25.BUDGET.values())) <= report25.LIMIT, "insufficient remaining allowance")


def run(live):
    root, arm = ROOT, "release"
    cases, meta = plan(not live)
    require(pilot.ROOT == root and pilot.code_hash() == meta["code"], "wrong sources")
    target = OUT / ("trial25-" + arm + ".json")
    if live:
        budget_check()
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
        for i, case in enumerate(cases):
            for n in pilot.provider_order(meters,i,int(arm == "candidate"),"trial20"):
                if not meters[n].stop:
                    rows[n].append(measure(case,admin,meters[n]))
                    require(meters[n].stop != "side_effect", "unexpected side effect")
    require(pilot.code_hash() == meta["code"] and plan(not live)[1] == meta, "changed run")
    if live:
        with target.open("x",encoding="utf8") as stream:
            json.dump(dict(meta, profiles=profiles, postgres=postgres, rows=rows,
                stopped={n:m.stop for n,m in meters.items()}, time=datetime.now(timezone.utc).isoformat()),
                stream,ensure_ascii=False,indent=2)
    for n,m in meters.items():
        failed = [r["id"] for r in rows[n] if not r["passed"]]
        print(n,len(rows[n]),len(m.calls),m.spent,m.stop,failed)
        if not live:
            require(len(rows[n]) == len(cases) and not failed, "rehearsal failed")



if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--live"]), "usage: release25.py [--live]")
    run(len(sys.argv)>1)
