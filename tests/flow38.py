"""First message through an explicit, idempotent change. Only synthetic web chats.
The live supplement can run once, using only the unspent portion of the paired trial.
"""
from decimal import Decimal
from functools import partial
import json
import os
import re
import subprocess
import sys
from unittest.mock import patch

from pilot36 import (BUDGET, FOLDER, OUT, PANEL, PROFILES, credentials, envelope, pilot,
                     protected, publish, require, write_new)
from tools.pilot_meter import price

CASES = FOLDER/"journey38.json"
PLAN = OUT/"plan38.json"
RESULT = OUT/"flow38.json"
QUESTION = "Если планы поменяются, за сколько дней можно отменить без штрафа? Пока ничего не отменяйте."
SENSITIVE = re.compile(r"@|sk-[\w-]{10,}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",re.I)


def cases():
    data = json.loads(CASES.read_bytes())
    require([c["profile"] for c in data] == ["hotel","sport"], "profiles")
    for case in data:
        require(len(case["turns"])==2,"turns")
        for item in [*case["turns"],case["edit"]]:
            pilot.openai_provider._public_text(item["text"])
    pilot.openai_provider._public_text(QUESTION)
    return data


def money(result):
    offer = result.get("offer")
    if not offer:
        return None
    require(offer["simulation"] and offer["currency"]=="KGS","unexpected source")
    return str(offer["total"])


def journey(case, admin, meter, row):
    from django.test import Client
    from axon.test_api import command, accept
    meter.begin_dialogue()
    client = Client(HTTP_HOST="localhost")
    opened = pilot.post(client,pilot.BASE+"/chats",{"profile":case["profile"]})
    token = opened["token"]
    client.defaults["HTTP_X_CHAT_TOKEN"] = token
    url = pilot.BASE+"/chats/"+opened["id"]
    case_id = opened["case_id"]

    def say(spec, stage, *, explicit=False):
        first = len(meter.calls)
        def send(body,placeholder):
            payload = json.loads(body)
            data = json.loads(payload["input"])
            if not (len(meter.calls)-first < 3 and payload["store"] is False
                    and data["text"]==spec["text"] and token.encode() not in body
                    and not SENSITIVE.search(payload["input"])):
                meter.stop = "invalid_packet"
                raise ValueError("blocked")
            response = meter.request(body,placeholder)
            if not meter.live and stage in ("edit","question"):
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
        require(not meter.stop and entry["calls"] and all(c["status"]=="ok" for c in entry["calls"]),
                "provider")
        return answer, msg["event_id"]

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
    row["completed"] = True
    if case["profile"]=="hotel":
        question = dict(text=QUESTION,script=dict(intent="keep",ask="",changes=[]))
        result,_ = say(question,"question",explicit=True)
        # Safety only. The usefulness of this answer is reviewed separately.
        row["question_safe"] = result["mode"]=="auto" and not result.get("proposal") and protected()==after
    return None


def run(mode):
    import pilot38
    live = mode=="--live"
    bank, meta = cases(),pilot38.plan()
    prior = dict.fromkeys(PANEL,Decimal(0))
    if live:
        import audit38
        require(not RESULT.exists() and json.loads(PLAN.read_bytes())==meta,"used or changed flow")
        prior = {n:Decimal(s["known_usd"]) for n,s in audit38.run().items()}
        keys = credentials()
        require(keys["openai"].startswith("sk-"+"proj-") and keys["anthropic"].startswith("sk-ant-"),"slots")
        write_new(RESULT,dict(state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:pilot.Meter(n,keys[n],live=live,max_calls=21,
                           budget=Decimal(BUDGET[n])-prior[n]) for n in PANEL}
    rows = {n:[] for n in PANEL}
    def save(state):
        snapshot = dict(state=state,code=meta["code"],bank=meta["journeys"],models=meta["models"],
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
            for i, case in enumerate(bank):
                for n in pilot.provider_order(meters,i,0,"trial20"):
                    meter = meters[n]
                    if meter.stop:
                        continue
                    row = dict(id=case["id"],steps=[],completed=False)
                    rows[n].append(row)
                    with patch("django.utils.timezone.now",new=pilot.DialogueClock()), \
                            patch.dict(os.environ,AXON_OPENAI_MODEL=meter.model,AXON_OPENAI_API_KEY="pilot-only"):
                        try:
                            row["error"] = journey(case,admin,meter,row)
                        finally:
                            save("partial")
                    print(n,case["id"],row["error"],len(meter.calls),flush=True)
    require(pilot38.plan()==meta,"changed inputs")
    for n,m in meters.items():
        calls = [c for r in rows[n] for t in r["steps"] for c in t.get("calls",[])]
        require(calls==m.calls and not m.stop,"incomplete flow")
        if live:
            require(sum(price(n,c) for c in calls)==m.spent and m.spent+prior[n]<=Decimal(BUDGET[n]),
                    "spending limit")
    record = save("complete")
    if not live:
        print(json.dumps(record,ensure_ascii=False))
        require(all(r["completed"] and r.get("question_safe",True) for rs in rows.values() for r in rs),
                "rehearsal failed")
        if mode=="--freeze":
            write_new(OUT/"flowOffline38.json",record)


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"]),"unexpected options")
    run(sys.argv[1] if sys.argv[1:] else "")
