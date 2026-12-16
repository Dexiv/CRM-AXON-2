"""0.26. Independent rerun of all unsuccessful cases on either model plus both clipped-withdrawal controls."""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import getpass, GetPassWarning
import json
from pathlib import Path
import sys
import warnings



import pilot26
from pilot26 import ROOT, OUT, require, PANEL, pilot, publish, PROFILES, measure
from report24 import load

BUDGET = {"openai":"0.025","anthropic":"0.047"}
PARENTS = {"fresh":"9fdfd4afcd2c48e02d2c66b5f06da7c83b3f511b117bfae48140b81d1d4008cc",
           "reference":"fa6017969cf58855c8e8e86e0ca1021228784a8cf21abf0a8629b2d5d45f4479"}
ARCHIVE = "cd76b5786b1c9d018481db7e7e813a3eddce0a4c75af8f7e8d105d27f8daac41"


def plan(offline=False):
    cases = []
    for group, sha in PARENTS.items():
        raw, _ = load(OUT/f"trial26-{group}.json",sha)
        pool, original = pilot26.plan(group)
        require(all(raw[k]==v for k,v in original.items()),"wrong source plan")
        disrupted = {r["id"] for rows in raw["rows"].values() for r in rows
                     if not r["passed"]}
        if offline:
            pool = pilot26.plan(group,True)[0]
        cases.extend(c for c in pool if c["id"] in disrupted)
    prior = [c for c in pilot.read_suite("dialogue")[0]
             if c["id"] in ("hotel_18_shortened_trip","sport_18_number_withdrawal")]
    require(pilot.digest(prior)==ARCHIVE,"changed controls")
    for case in prior:
        case["language"] = "ru" if case["profile"] == "hotel" else "mixed"
        for t in case["turns"]:
            if offline:
                for change in t["script"]["changes"]:
                    if change["value"] is None:
                        change["evidence"] = t["text"]
            else:
                del t["script"]
        cases.append(case)
    for c in cases:
        for t in c["turns"]:
            require(("script" in t) == offline,"mixed inputs")
            pilot.openai_provider._public_text(t["text"])
    cap = sum(Decimal(v) for limits in [*pilot26.BUDGET.values(), BUDGET] for v in limits.values())
    require(cap <= Decimal("0.250"),"budget exceeded")
    return cases, dict(group="recheck", mode="offline" if offline else "live",
        code=pilot26.CODE, parents=PARENTS, script=pilot.file_hash(Path(__file__)),
        bank=ARCHIVE, guides=pilot26.GUIDE_HASH, cases=pilot.digest(cases),
        clock=pilot.START.isoformat(), budget=BUDGET, allowance=4,
        max_calls=3*sum(len(c["turns"]) for c in cases),models={n:pilot.RATES[n][0] for n in PANEL})


def run(live):
    arm = 'recheck'
    root = ROOT
    cases, meta = plan(not live)
    require(pilot.ROOT == root and pilot.code_hash() == meta["code"], "wrong sources")
    target = OUT / ("trial26-" + arm + ".json")
    if live:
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
            for row in rows[n]:
                if not row["passed"]:
                    print(str(row)[-1900:])
            require(len(rows[n]) == len(cases) and not failed, "rehearsal failed")



if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--live"]), "usage: recheck26.py [--live]")
    run(len(sys.argv)>1)
