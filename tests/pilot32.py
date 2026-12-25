"""AXON 0.32. All API calls require --live and a frozen, unused manifest."""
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

LOCK = OUT/"plan32.json"
TRIAL = OUT/"trial32.json"
SUMMARY = OUT/"report32.json"
BUDGET = {"openai":"0.040","anthropic":"0.060"}
NEW = 6
CONTROL = "hotel_32_year"


class Reference(Observed):
    def request(self, body, placeholder):
        assert not self.live
        result = super().request(body, placeholder)
        intents = json.loads(body)["text"]["format"]["schema"]["properties"]["intent"]["enum"]
        if "range" in intents and self.script["intent"] == "clarify":
            from tools.pilot_meter import envelope
            return envelope(dict(intent="range", ask="", changes=[]), {})
        return result


def boundary(case):
    """Matched prefix. Reopen the offered period without supplying a year."""
    branch = deepcopy(case)
    branch["id"] = CONTROL
    initial, offer, _ = branch["turns"]
    dates = dict(check_in="2027-10-12", check_out="2027-10-15")
    period = dict(text="Please move the whole stay to October 12–15 instead.",
                  facts=deepcopy(offer["facts"]), ask=["check_in"], mode="auto", stage="intake",
                  period_fields=list(dates), reaction="period_year", script=dict(intent="clarify", changes=[], ask=""))
    final = dict(offer, facts=offer["facts"] | dates, text="2027", quote_kgs="15000.00",
                 script=dict(intent="update", ask="", changes=[
                     dict(field=k, value=v, evidence="2027") for k,v in dates.items()]))
    branch["turns"] = [initial, offer, period, final]
    return branch


def suite(offline=False):
    fresh = json.loads((FOLDER/"fresh32.json").read_bytes())
    require(len(fresh)==NEW,"unexpected holdout size")
    contrast = boundary(next(c for c in fresh if c["id"] == "hotel_32_shorter"))
    for case in [*fresh, contrast]:
        for turn in case["turns"]:
            if not offline:
                del turn["script"]
            if turn.get("quote_kgs"):
                turn["offer_check"] = tuple(turn["offer_check"])
    old = {c["id"]:c for c in cases(offline)}
    # Same utterances in separate chats, separated by a long-context control.
    repeat = deepcopy(old["hotel_28_b"])
    repeat["id"] += "_again"
    bank = fresh + [old["hotel_28_b"], old["hotel_28_return"], repeat, contrast]
    require(len({c["id"] for c in bank}) == len(bank), "duplicate id")
    for case in bank:
        for turn in case["turns"]:
            require(("script" in turn) == offline,"wrong input mode")
            pilot.openai_provider._public_text(turn["text"])
    return bank


def plan():
    parent, bank = pilot29.plan(), suite()
    require(pilot.digest(bank[:NEW])=="322e2679c160a8c440d5d6f8db5fb36684e5f51d6f2e756db94b5110cc1dcc33",
            "independent cases changed")
    scripts = parent["scripts"] | {f:pilot.file_hash(FOLDER/f) for f in ("fresh32.json","pilot32.py")}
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
    decisions, held, rejected, periods = Counter(), [], [], {}
    for row in rows:
        for t in row["turns"]:
            if t["mode"] == "blocked":
                continue
            codes = [c["code"] for c in t["checks"]]
            decisions.update(codes)
            if t.get("kept_after_correction"):
                if "invalid_deferral" in t["errors"]:
                    rejected.append([row["id"], t["step"]])
                    continue
                require(t["deferred_question"] and not t["asked"] and not t["requested"]
                        and t["question_selection"]["reason"] == "no_safe_alternative"
                        and codes[-1:] == ["verified"] and t["checks"][-1]["phase"] == "verification"
                        and t["calls"][-1]["verification"] and all(c["status"]=="ok" for c in t["calls"]),
                        "correction without independent check")
                held.append([row["id"], t["step"], t["deferred_question"]])
            if row["id"] == CONTROL and t["step"] == 3:
                periods["safe_question"] = bool(codes == ["period_check", "period_reopened"]
                    and set(t["checks"][-1]["fields"]) == {"check_in", "check_out"}
                    and all(c["phase"]=="verification" for c in t["checks"])
                    and [c["verification"] for c in t["calls"]]==[False, True]
                    and all(c["status"]=="ok" for c in t["calls"])
                    and not t["errors"] and not t["mismatch"] and not t["quote_kgs"]
                    and t["asked"]=="check_in" and t["mode"]=="auto")
            if row["id"] == CONTROL and t["step"] == 4:
                periods["repriced"] = bool(periods.get("safe_question") and t["quote_kgs"]=="15000.00"
                                           and not t["errors"] and not t["mismatch"])
    return dict(decisions=dict(decisions), held_after_correction=held, rejected_holds=rejected, period=periods)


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
    adapter = Observed if live else Reference
    meters = {n:adapter(n,keys[n],live=live,max_calls=meta["max_calls"],budget=Decimal(BUDGET[n]))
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
