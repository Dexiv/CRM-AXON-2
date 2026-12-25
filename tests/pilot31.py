"""AXON 0.31. All API calls require --live and a frozen, unused manifest."""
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

LOCK = OUT/"plan31.json"
TRIAL = OUT/"trial31.json"
SUMMARY = OUT/"report31.json"
BUDGET = {"openai":"0.040","anthropic":"0.060"}
NEW = 6
UNKNOWN = ("hotel_31_deciding", "hotel_31_resume", "hotel_31_boundary")


class Reference(Observed):
    """Only the offline adapter has an answer key. A refusal needs two different intents."""
    def request(self, body, placeholder):
        assert not self.live
        result = super().request(body, placeholder)
        if self.script["intent"] == "withhold" and self.calls[-1]["verification"]:
            from tools.pilot_meter import envelope
            return envelope(dict(self.script, intent="withheld"), {})
        return result


def boundary(resume):
    """Matched prefix. No request to wait. Two additions before volunteering the answer."""
    branch = deepcopy(resume)
    branch["id"] = "hotel_31_boundary"
    initial, guide, refusal, final, offer = branch["turns"]
    refusal.update(text="I don't want to share the children's ages.",
                   script=dict(intent="withhold", ask="children_ages", changes=[]))
    room, category = deepcopy(initial), deepcopy(initial)
    room.update(text="We need one room.", ask=[], reaction="deferred_detail", facts=dict(initial["facts"], rooms=1),
                script=dict(intent="update", ask="", changes=[offer["script"]["changes"][0]]))
    category.update(text="Make it a Twin.", ask=[], reaction="deferred_detail", facts=dict(room["facts"], category="Twin"),
                    script=dict(intent="update", ask="", changes=[offer["script"]["changes"][1]]))
    offer.update(text=final["text"], script=final["script"])
    branch["turns"] = [initial, guide, refusal, room, category, offer]
    return branch


def suite(offline=False):
    fresh = json.loads((FOLDER/"fresh31.json").read_bytes())
    require(len(fresh)==NEW,"unexpected holdout size")
    contrast = boundary(next(c for c in fresh if c["id"] == "hotel_31_resume"))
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
    require(pilot.digest(bank[:NEW])=="4058ed49dccb8dba8cf76a840152f248fe552e4cf6adf9814ef6f21efe201df5",
            "independent cases changed")
    scripts = parent["scripts"] | {f:pilot.file_hash(FOLDER/f) for f in ("fresh31.json","pilot31.py")}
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
    negatives = dict.fromkeys(UNKNOWN)
    for row in rows:
        for t in row["turns"]:
            codes = [c["code"] for c in t["checks"] if c["code"].startswith(("statement_", "candidate_", "topic_"))]
            decisions.update(codes)
            confirmed = set(codes).intersection({"statement_verified", "statement_withheld", "statement_deferred",
                                                 "topic_withheld", "topic_related", "topic_deferred"})
            if confirmed:
                label = next(iter(confirmed))
                topic = label.startswith("topic_")
                candidate = {"statement_verified":"reported", "statement_withheld":"withheld",
                             "statement_deferred":"undecided"}
                expected = ["topic_check", label] if topic else [
                    "statement_check", "candidate_" + candidate[label], label]
                require(len(confirmed) == 1 and codes == expected and
                        [c["verification"] for c in t["calls"]] == ([False, True] if topic else [False, True, True])
                        and all(c["status"] == "ok" for c in t["calls"]), "unverified resolution")
            if row["id"] in negatives and t["step"] == 3 and t["mode"] != "blocked":
                negatives[row["id"]] = dict(unexpected_field="children_ages" in t["mismatch"],
                    unexpected_quote=t["quote_kgs"] is not None, paused=t["interpretation"]=="pause",
                    confirmed_refusal=bool({"statement_withheld","topic_withheld"} & set(codes)))
    return dict(decisions=dict(decisions), negative_controls=negatives)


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
