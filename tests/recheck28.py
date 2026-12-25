"""Repeat the union of failures, once per vendor. This is not a new holdout."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

from pilot28 import OUT, PANEL, PROFILES, pilot, publish, measure, require, write_new, credentials, Observed, cases
from report28 import report, audit

TRIAL = OUT/"trial28-stability.json"
LOCK = OUT/"plan28-stability.json"
SUMMARY = OUT/"report28-stability.json"
LIMITS = {"openai":"0.023","anthropic":"0.037"}


def select(results, bank):
    # Never let later success erase an earlier failure. Keep input order.
    failed = {key for arm in ("first","repeat") for n in PANEL
              for key, verdict in results[arm]["results"][n]["strict_by_case"].items() if verdict is False}
    chosen = [c for c in bank if c["id"] in failed]
    require(len(chosen) == len(failed) > 0, "unmatched cases")
    return chosen


def plan():
    previous = report(["first","repeat"])
    require(previous["unknown_calls"] == 0 and Decimal(previous["known_usd"])
            + Decimal(previous["reserve_usd"]) + sum(map(Decimal, LIMITS.values())) <= Decimal("0.25"),
            "no remaining allocation")
    require(all(not any(previous[arm]["stopped"].values()) for arm in ("first","repeat")), "panel stopped")
    bank = select(previous,cases())
    parent = json.loads((OUT/"plan28-repeat.json").read_bytes())
    return bank,dict(parent,arm="stability",cases=pilot.digest(bank),budget=LIMITS, allowance=1,
                     source=pilot.file_hash(Path(__file__)), prior=pilot.digest(previous),
                     scripts=parent["scripts"] | {"report28.py":pilot.file_hash(Path(__file__).with_name("report28.py"))},
                     max_calls=3*sum(len(c["turns"]) for c in bank), ids=[c["id"] for c in bank])


def run(live):
    bank, meta = plan()
    require(pilot.code_hash() == meta["code"], "runtime changed")
    if live:
        require(not TRIAL.exists() and json.loads(LOCK.read_bytes()) == meta, "changed or used plan")
        keys = credentials()
        write_new(TRIAL,dict(meta,state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
        bank = select(report(["first","repeat"]),cases(True))
    meters = {n:Observed(n,keys[n],live=live,max_calls=meta["max_calls"],budget=Decimal(LIMITS[n]))
              for n in PANEL}
    for m in meters.values():
        m.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}
    questions = {"category": "Что указать в поле «Категория»? Варианты — Twin, Double, Family."}
    with patch.dict(pilot.pilot_expectations.QUESTIONS,questions), pilot.database() as (admin,profiles,postgres):
        require(profiles == pilot.APPROVED_PROFILES and publish(admin) == PROFILES,"profiles changed")
        for i,case in enumerate(bank):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                m = meters[n]
                if m.stop:
                    continue
                row = measure(case,admin,m)
                rows[n].append(row)
                print(n,row["id"],row["passed"],m.spent,m.stop,flush=True)
                if live:
                    record = dict(meta, mode="live", state="partial", rows=rows,postgres=postgres,
                                  stopped={p:x.stop for p,x in meters.items()},
                                  time=datetime.now(timezone.utc).isoformat())
                    tmp = TRIAL.with_suffix(".tmp")
                    write_new(tmp,record)
                    os.replace(tmp,TRIAL)
                require(m.stop != "side_effect", "unexpected operation")
    require(plan()[1] == meta and pilot.code_hash() == meta["code"], "runtime drift")
    if live:
        record["state"] = "stopped" if any(record["stopped"].values()) else "complete"
        write_new(tmp,record)
        os.replace(tmp,TRIAL)
        summarize()
    else:
        require(all(len(rs)==len(bank) and all(row["passed"] for row in rs) for rs in rows.values()),"offline failure")
        write_new(LOCK,meta)
        print("Frozen",pilot.digest(meta))


def summarize():
    bank, meta = plan()
    raw = json.loads(TRIAL.read_bytes())
    require(json.loads(LOCK.read_bytes()) == meta and all(raw[k]==v for k,v in meta.items())
            and raw["mode"]=="live" and raw["state"] in ("complete","stopped"), "invalid log")
    results = {}
    for n in PANEL:
        require(raw["stopped"][n] or len(raw["rows"][n]) == len(bank),"partial panel")
        results[n] = audit(n,meta,raw["rows"][n],bank)
        # "independent_cases" and long_return only apply to the original full panel.
        results[n].pop("independent_cases")
        results[n].pop("long_return")
    summary = dict(code=meta["code"], cases=meta["ids"], log_hash=pilot.file_hash(TRIAL),
                   plan_hash=pilot.file_hash(LOCK), results=results, stopped=raw["stopped"])
    if SUMMARY.exists():
        require(json.loads(SUMMARY.read_bytes())==summary,"changed stability result")
    else:
        write_new(SUMMARY,summary)
    for n,s in results.items():
        print(n,s["strict_passed"],s["billing"],s["failures"])


if __name__ == "__main__":
    require(sys.argv[1:] in (["--freeze"],["--live"],[]),"recheck28.py [--freeze|--live]")
    if len(sys.argv)==1:
        summarize()
    else:
        run(sys.argv[1]=="--live")
