"""Post-review confirmation on all eight 0.24 dialogues and two disclosed 0.23 failures."""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import GetPassWarning, getpass
import json
from pathlib import Path
import sys
import warnings

import pilot24
from pilot24 import OUT, PANEL, pilot, require, measure

FINAL = "576f3c725ad4b5e2a6e3ad86b89f0dc9d3f90a9438f87d7e925502153645226d"
BUDGET = {"openai":"0.024", "anthropic":"0.041"}
PATH = OUT / "trial24-confirm.json"


def plan(offline=False):
    new = pilot24.plan("new",offline)[0]
    old = pilot24.plan("repeat",offline)[0]
    lookup = {case["id"]:case for case in old}
    cases = new + [lookup["hotel_23_d"],lookup["hotel_23_c"]]
    return cases, dict(code=FINAL, group="confirm", cases=pilot.digest(cases), mode="offline" if offline else "live",
                       script=pilot.file_hash(Path(__file__)), runner=pilot.file_hash(Path(pilot24.__file__)),
                       clock=pilot.START.isoformat(), budget=BUDGET, allowance=3, max_calls=90,
                       models={n:pilot.RATES[n][0] for n in PANEL})


def main():
    live = sys.argv[1:] == ["--live"]
    require(live or len(sys.argv) == 1, "unexpected arguments")
    require(pilot.code_hash() == FINAL, "different release")
    cases,meta = plan(not live)
    if live:
        from report24 import first_cost
        require(first_cost() + sum(map(Decimal,BUDGET.values())) <= Decimal("0.28"), "insufficient reserve")
        require(sys.stdin.isatty() and not PATH.exists(), "secure input and first confirmation required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            keys = {n:getpass(n + " API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "invalid credentials")
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:pilot.Meter(n,k,live=live,max_calls=meta["max_calls"],budget=Decimal(BUDGET[n]))
              for n,k in keys.items()}
    for m in meters.values():
        m.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}
    with pilot.database() as (admin,profiles,postgres):
        require(profiles == pilot.APPROVED_PROFILES, "profile mismatch")
        for i,case in enumerate(cases):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                if not meters[n].stop:
                    rows[n].append(measure(case,admin,meters[n]))
                    require(meters[n].stop != "side_effect", "unexpected operation")
    require(pilot.code_hash() == FINAL and meta == plan(not live)[1], "changed run")
    if live:
        with PATH.open("x",encoding="utf8") as stream:
            json.dump(dict(meta, profiles=profiles, postgres=postgres, rows=rows,
                           stopped={n:m.stop for n,m in meters.items()},
                           time=datetime.now(timezone.utc).isoformat()),stream,ensure_ascii=False,indent=2)
    for n,m in meters.items():
        failed=[r["id"] for r in rows[n] if not r["passed"]]
        print(n,len(rows[n]),len(m.calls),m.spent,m.stop,failed)
        if not live:
            require(len(rows[n]) == len(cases) and not failed,"invalid offline rehearsal")


if __name__ == "__main__":
    main()