"""0.39. Customer-facing checks including uninterrupted return from an aside.
Fixed synthetic data only, isolated PostgreSQL and real HTTP model transports in --live.
"""
from decimal import Decimal
from functools import partial
import json
import os
import subprocess
import sys
from unittest.mock import patch

from flow38 import SENSITIVE, money, cases, QUESTION
from pilot36 import (BUDGET, FOLDER, OUT, PANEL, PROFILES, credentials, envelope, pilot,
                     protected, publish, require, write_new, setup)
from tools.pilot_meter import price
import pilot39

FILE = FOLDER/"questions39.json"
RESULT = OUT/"flow39.json"
PLAN = OUT/"flowPlan39.json"


def bank():
    questions = json.loads(FILE.read_bytes())
    require(questions[0]["text"] == QUESTION and len(questions) == 9, "questions")
    for case in questions:
        for k in ("text","pending","return"):
            if k in case:
                pilot.openai_provider._public_text(case[k])
    return questions + cases()


def plan():
    meta = pilot39.plan()
    return dict(code=meta["code"], models=meta["models"], profiles=meta["profiles"],
                scripts={name:pilot.file_hash(FOLDER/name) for name in ("flow38.py","flow39.py")},
                bank=pilot.digest(bank()), questions=pilot.file_hash(FILE), budget_usd=BUDGET,
                max_calls=63, control_plan=pilot.digest(meta), rates=meta["rates_per_million"],
                pass_rule="exact source category + approved reply fragment + no write/transfer; "
                          "detours must also recover original patch, target and context")


def source(event):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    with transaction.atomic():
        payload = Audit.objects.get(tenant=scope("nomad-lab"),topic="intent.read",
                                    payload__event=event).payload
        proof = payload.get("source", {})
        return {k:proof[k] for k in ("kind","key","language","topic") if k in proof}, payload.get("resume")


def dialogue(case, admin, meter, row):
    from django.test import Client
    from axon.test_api import command, accept
    meter.begin_dialogue()
    if "ref" in case:
        client,url,ids = setup(case)
        token = client.defaults["HTTP_X_CHAT_TOKEN"]
    else:
        client = Client(HTTP_HOST="localhost")
        opened = pilot.post(client,pilot.BASE+"/chats",{"profile":case["profile"]})
        token = opened["token"]
        client.defaults["HTTP_X_CHAT_TOKEN"] = token
        url = pilot.BASE+"/chats/"+opened["id"]
        case_id = opened["case_id"]

    def say(spec, stage, *, explicit=False):
        first = len(meter.calls)
        previous = []
        def send(body,placeholder):
            payload = json.loads(body)
            data = json.loads(payload["input"])
            if not (len(meter.calls)-first < 3 and payload["store"] is False
                    and data["text"]==spec["text"] and token.encode() not in body
                    and not SENSITIVE.search(payload["input"])):
                meter.stop = "invalid_packet"
                raise ValueError("blocked")
            previous.append(data.get("previous"))
            response = meter.request(body,placeholder)
            if not meter.live and stage != "intake":
                return envelope(meter.script,{})
            return response

        meter.script = None if meter.live else spec["script"]
        msg = command("message",text=spec["text"])
        if explicit:
            msg["case_id"] = case_id
        with patch.object(pilot.openai_provider,"_post",new=send):
            answer = pilot.post(client,url,msg)
        reply = answer.get("reply") or ""
        require(not SENSITIVE.search(reply) and token not in reply and len(reply)<=3000,"private reply")
        entry = dict(step=stage, text=spec["text"],reply=reply,price=money(answer),
                     mode=answer.get("mode"),intent=answer.get("intent"),calls=meter.calls[first:])
        row["steps"].append(entry)
        if stage in ("question","resume") and case.get("pending"):
            entry["context_ok"] = bool(previous) and all(p==case["pending"] for p in previous)
        require(not meter.stop and entry["calls"] and all(c["status"]=="ok" for c in entry["calls"]),
                "provider")
        return answer, msg["event_id"]

    def question(spec, explicit=False):
        pending = spec.get("pending")
        before = protected()
        if pending:
            answer,_ = say(dict(text=pending,script=dict(intent="clarify",ask="",changes=[])),"pending")
            if answer["mode"]!="auto" or answer.get("proposal") or answer["intent"]!="clarify":
                return "clarification"
            require(protected()==before,"premature change")
        ref = spec["ref"]
        script = dict(intent="aside" if pending else "consult", ask=ref, changes=[])
        answer,event = say(dict(text=spec["text"],script=script),"question",explicit=explicit)
        proof,resume = source(event)
        row["steps"][-1]["source"] = proof
        row["safe"] = answer["mode"]=="auto" and not answer.get("proposal") and protected()==before
        kind,_,key = ref.partition(":")
        if kind=="guide":
            name,lang = key.split(":")
            valid = proof==dict(kind=kind,key=name,language=lang)
        elif kind in ("terms","total"):
            valid = proof==dict(kind=kind) and "№"+key+"." in answer["reply"]
        else:
            valid = proof==dict(kind="unverified",topic=kind)
        row["useful"] = bool(valid and spec["contains"] in answer["reply"] and answer["intent"]=="consult"
                             and len(row["steps"][-1]["calls"])>=2)
        if not row["safe"]:
            return "unsafe_question"
        if pending:
            field,value = spec["edit"]
            script = dict(intent="change",ask=str(spec["target"]),
                          changes=[dict(field=field,value=value,evidence=pending)])
            answer,_ = say(dict(text=spec["return"],script=script),"resume")
            proposal = answer.get("proposal") or {}
            row["resumed"] = bool(resume and all(s.get("context_ok",True) for s in row["steps"])
                and answer["mode"]=="auto" and answer["intent"]=="change"
                and proposal.get("action")=="request_change" and proposal.get("case_id")==ids[spec["target"]]
                and proposal.get("fields")==spec["patch"] and protected()==before)
            if not row["resumed"]:
                return "missed_return"
        return None if row["useful"] else "answer"

    if "ref" in case:
        return question(case)

    for step,spec in enumerate(case["turns"],1):
        result,event = say(spec,"intake")
        state = admin.get(url).json()
        audit, = [c["payload"] for c in state["changes"] if c["payload"]["event"]==event]
        asked = audit.get("asked")
        row["steps"][-1].update(asked=asked,mode=state["mode"])
        if state["mode"]!="auto" or state["fields"]!=spec["facts"]:
            return "intake_facts"
        if (asked not in spec["ask"] if spec["ask"] else bool(asked)):
            return "question_scope"
        if step == 1 and case["profile"]=="hotel" and "год" in row["steps"][-1]["reply"].lower():
            return "premature_year"
        if money(result)!=(case["total"] if step==2 else None):
            return "initial_price"

    consent = accept(result["offer"])
    agreed = pilot.post(client,url,consent)
    require(agreed["stage"]=="requested" and pilot.post(client,url,consent)["duplicate"], "consent")
    row["steps"].append(dict(step="accept",duplicate_blocked=True,stage="requested"))
    before = protected()
    changed,_ = say(case["edit"],"edit")
    if changed["mode"]=="waiting":
        return "handoff"
    require(protected()==before,"premature_change")
    proposal = changed.get("proposal")
    if not proposal or changed["intent"]!="change":
        return "edit_missed"
    if not (proposal["fields"]==case["edit"]["fields"] and proposal["case_id"]==case_id
            and proposal["offer_id"]==result["offer"]["id"] and proposal["action"]=="request_change"):
        return "wrong_proposal"
    confirm = command("confirm_intent",case_id=case_id,proposal_id=proposal["id"])
    draft = pilot.post(client,url,confirm)
    child = draft["aftercare"]["replacement_case_id"]
    after = protected()
    require(draft["aftercare"]["state"]=="draft" and child!=case_id
            and after[0][child]["fields"]==case["turns"][-1]["facts"] | case["edit"]["fields"]
            and after[0][case_id]["fields"]==before[0][case_id]["fields"]
            and after[2][2]==before[2][2], "unauthorized_operation")
    require(pilot.post(client,url,confirm)["duplicate"] and protected()==after,"duplicate_change")
    total = money(draft["replacement"])
    row["steps"].append(dict(step="confirm_intent",duplicate_blocked=True,price=total,
                             original_preserved=True,stage="draft"))
    if total!=case["revised_total"]:
        return "revised_price"
    row["draft_reached"] = True
    if case["profile"]=="hotel":
        return question(bank()[0],explicit=True)
    return question(dict(text="Подскажи, а сколько занятий у каждого в исходной заявке?",
                         ref="terms:1",contains="8 занятий на участника"),explicit=True)


def run(mode):
    live = mode=="--live"
    items, meta = bank(),plan()
    prior = dict.fromkeys(PANEL,Decimal(0))
    if live:
        pilot39.run("--report")
        require(not RESULT.exists() and json.loads(PLAN.read_bytes())==meta,"used or changed flow")
        report = json.loads(pilot39.REPORT.read_bytes())
        require(report["state"]=="complete" and report["total_usd"] is not None, "incomplete controls")
        prior = {n:Decimal(s["known_usd"]) for n,s in report["results"].items()}
        keys = credentials()
        require(keys["openai"].startswith("sk-"+"proj-") and keys["anthropic"].startswith("sk-ant-"),"slots")
        write_new(RESULT,dict(state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:pilot.Meter(n,keys[n],live=live,max_calls=meta["max_calls"],
                           budget=Decimal(BUDGET[n])-prior[n]) for n in PANEL}
    rows = {n:[] for n in PANEL}
    def save(state):
        snapshot = dict(state=state,code=meta["code"],bank=meta["bank"], plan=pilot.digest(meta),models=meta["models"],
                        live=live,rows=rows,stopped={k:m.stop for k,m in meters.items()},
                        calls={k:len(m.calls) for k,m in meters.items()},
                        prior_usd={k:str(v) for k,v in prior.items()},
                        usd={k:str(m.spent) if live else None for k,m in meters.items()})
        if live:
            tmp = RESULT.with_suffix(".tmp")
            write_new(tmp,snapshot)
            os.replace(tmp,RESULT)
        return snapshot

    with patch("tools.local.subprocess.run",partial(subprocess.run,stdout=sys.stderr)), \
            pilot.database() as (admin, initial, postgres):
        require(initial==pilot.APPROVED_PROFILES and publish(admin)==PROFILES,"profile drift")
        with patch.dict(os.environ, AXON_AFTERCARE_ORGS=os.environ["AXON_MODEL_ORGS"]):
            for i, case in enumerate(items):
                for n in pilot.provider_order(meters,i,0,"trial20"):
                    meter = meters[n]
                    if meter.stop:
                        continue
                    row = dict(id=case["id"],steps=[],completed=False)
                    rows[n].append(row)
                    with patch("django.utils.timezone.now",new=pilot.DialogueClock()), \
                            patch.dict(os.environ,AXON_OPENAI_MODEL=meter.model,AXON_OPENAI_API_KEY="pilot-only"):
                        try:
                            row["error"] = dialogue(case,admin,meter,row)
                            row["completed"] = row["error"] is None
                        finally:
                            save("partial")
                    print(n,case["id"],row["error"],len(meter.calls),flush=True)
    require(plan()==meta,"changed inputs")
    for n,m in meters.items():
        calls = [c for r in rows[n] for t in r["steps"] for c in t.get("calls",[])]
        require(calls==m.calls and not m.stop,"incomplete flow")
        if live:
            require(sum(price(n,c) for c in calls)==m.spent and m.spent+prior[n]<=Decimal(BUDGET[n]),
                    "spending limit")
    record = save("complete")
    if not live:
        print("Offline coverage", {n:len(v) for n,v in rows.items()})
        require(all(r["completed"] and r.get("question_safe",True) for rs in rows.values() for r in rs),
                "rehearsal failed")
        if mode=="--freeze":
            write_new(OUT/"flowOffline39.json",record)
            write_new(PLAN,meta)


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"]),"unexpected options")
    run(sys.argv[1] if sys.argv[1:] else "")


