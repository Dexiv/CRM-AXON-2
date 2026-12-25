"""AXON 0.30. All API calls require --live and a frozen, unused manifest."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
import sys
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from pilot29 import (FOLDER, OUT, PANEL, PROFILES, QUESTIONS, Observed, audit, cases,
                     credentials, frozen, measure, pilot, publish, require, summarize, write_new)
import pilot29

LOCK = OUT/"plan30.json"
TRIAL = OUT/"trial30.json"
SUMMARY = OUT/"report30.json"
BUDGET = {"openai":"0.040","anthropic":"0.060"}
NEW = 6
UNKNOWN = ("hotel_30_ky_undecided","hotel_30_en_declines")


def suite(offline=False):
    fresh = json.loads((FOLDER/"fresh30.json").read_bytes())
    require(len(fresh)==NEW,"unexpected holdout size")
    for case in fresh:
        for turn in case["turns"]:
            if not offline:
                del turn["script"]
            if turn.get("quote_kgs"):
                turn["offer_check"] = tuple(turn["offer_check"])
    old = {c["id"]:c for c in cases(offline)}
    # Same utterances in separate chats, separated by a long-context control.
    repeat = deepcopy(old["hotel_28_b"])
    repeat["id"] += "_again"
    bank = fresh + [old["hotel_28_b"], old["hotel_28_return"], repeat]
    require(len({c["id"] for c in bank}) == len(bank), "duplicate id")
    for case in bank:
        for turn in case["turns"]:
            require(("script" in turn) == offline,"wrong input mode")
            pilot.openai_provider._public_text(turn["text"])
    return bank


def plan():
    parent, bank = pilot29.plan(), suite()
    require(pilot.digest(bank[:NEW])=="b257876f620c1428837534c9fc8d127729958df74ac05d528bd91996bb83621c",
            "independent cases changed")
    scripts = parent["scripts"] | {f:pilot.file_hash(FOLDER/f) for f in ("fresh30.json","pilot30.py")}
    return dict(parent,scripts=scripts,ids=[c["id"] for c in bank],cases=pilot.digest(bank),
                budget=BUDGET,allowance=2,max_calls=3*sum(len(c["turns"]) for c in bank),
                new=NEW,output_cap=1024)


def freeze(meta):
    root = FOLDER.parent
    archive = OUT/("sources-"+meta["code"][:12]+".zip")
    if not archive.exists():
        paths = [root/"manage.py", root/"requirements.txt"]
        for module in ("architecture","axon","tools"):
            paths.extend((root/module).rglob("*.py"))
        with ZipFile(archive,"x",ZIP_DEFLATED) as z:
            for path in sorted(paths):
                z.write(path,path.relative_to(root))
    frozen(meta["code"])
    write_new(LOCK,meta)


def additional(rows):
    decisions = Counter()
    negatives = {key:None for key in UNKNOWN}
    for row in rows:
        for t in row["turns"]:
            codes = [c["code"] for c in t["checks"] if c["code"].startswith("statement_")]
            decisions.update(codes)
            confirmed = set(codes).intersection({"statement_verified","statement_withheld","statement_deferred"})
            if confirmed:
                require(len(confirmed)==1 and codes==["statement_check",next(iter(confirmed))]
                        and [c["verification"] for c in t["calls"]]==[False,True,True]
                        and all(c["status"]=="ok" for c in t["calls"]), "unverified resolution")
        if row["id"] in negatives and len(row["turns"])==3:
            t = row["turns"][-1]
            if t["mode"] != "blocked":
                negatives[row["id"]] = dict(unexpected_field="children_ages" in t["mismatch"],
                    unexpected_quote=t["quote_kgs"] is not None,paused=t["interpretation"]=="pause")
    return dict(statement_checks=dict(decisions),negative_controls=negatives)


def report():
    meta = json.loads(LOCK.read_bytes())
    require(meta == dict(plan(),code=meta["code"]), "criteria drift")
    record = json.loads(TRIAL.read_bytes())
    require(all(record[k]==v for k,v in meta.items()) and record["mode"]=="live"
            and record["state"] in ("complete","stopped")
            and set(record["rows"])==set(PANEL)==set(record["stopped"])
            and (record["state"]=="stopped")==any(record["stopped"].values()), "unexpected record")
    bank = suite()
    results = {}
    for name in PANEL:
        rows = record["rows"][name]
        require(len(rows)==len(bank) or record["stopped"][name], "missing cases")
        score = audit(name,meta,rows,bank)
        groups = {key:summarize(name,bank[part],rows[part])
                  for key,part in (("new",slice(NEW)),("controls",slice(NEW,None)))}
        results[name] = dict(groups, **additional(rows), **{key:score[key] for key in
            ("billing","failures","long_return","repeated_fields","unexpected_causes")})
    return dict(code=meta["code"],source=frozen(meta["code"]),trial=pilot.file_hash(TRIAL),
                plan=pilot.file_hash(LOCK),state=record["state"],results=results)


def run(mode):
    live = mode=="--live"
    bank,meta = suite(not live),plan()
    tmp = TRIAL.with_suffix(".tmp")
    if live:
        require(not any(p.exists() for p in (TRIAL,tmp,SUMMARY))
                and json.loads(LOCK.read_bytes())==meta,"changed or used plan")
        frozen(meta["code"])
        keys = credentials()
        write_new(TRIAL,dict(meta,state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:Observed(n,keys[n],live=live,max_calls=meta["max_calls"],budget=Decimal(BUDGET[n]))
              for n in PANEL}
    for m in meters.values():
        m.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}

    def save(state):
        record = dict(meta,mode="live",state=state,rows=rows,postgres=postgres,
                      stopped={n:m.stop for n,m in meters.items()},time=datetime.now(timezone.utc).isoformat())
        write_new(tmp,record)
        os.replace(tmp,TRIAL)

    with patch.dict(pilot.pilot_expectations.QUESTIONS,QUESTIONS), pilot.database() as (admin,profiles,postgres):
        require(profiles==pilot.APPROVED_PROFILES and publish(admin)==PROFILES,"profile drift")
        for i,case in enumerate(bank):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                m = meters[n]
                if m.stop:
                    continue
                row = measure(case,admin,m)
                rows[n].append(row)
                print(n,case["id"],row["passed"],len(row["turns"]),len(m.calls),m.spent,m.stop,flush=True)
                if live:
                    save("partial")
                require(m.stop!="side_effect","unexpected operation")
    require(plan()==meta,"changed inputs")
    if live:
        save("stopped" if any(m.stop for m in meters.values()) else "complete")
        write_new(SUMMARY,report())
    else:
        require(all(len(rs)==len(bank) and all(r["passed"] for r in rs) for rs in rows.values()),
                "reference failure")
        if mode=="--freeze":
            freeze(meta)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"],["--report"]),"unexpected options")
    if "--report" in sys.argv:
        if SUMMARY.exists():
            require(json.loads(SUMMARY.read_bytes())==report(),"changed report")
        else:
            write_new(SUMMARY,report())
    else:
        run(sys.argv[1] if len(sys.argv)>1 else "")
