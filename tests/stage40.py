"""Paired 0.40 synthetic HTTP trials. Offline unless a signed-off plan is frozen and --live is given."""
from decimal import Decimal
from functools import partial
import json
import os
import subprocess
import sys
from unittest.mock import patch

import check_flow39
import flow39
import return39
from flow39 import (BUDGET, FOLDER, OUT, PANEL, PROFILES, SENSITIVE, credentials,
                    envelope, pilot, publish, require, write_new)
from pilot36 import SCENARIOS, SECOND, protected

PLAN = OUT/"plan40.json"
TRIAL = OUT/"trial40.json"
OFFLINE = OUT/"offline40.json"


def items():
    cases = json.loads((FOLDER/"questions40.json").read_bytes())
    require(len(cases)==11, "size")
    for case in cases:
        for turn in case["turns"]:
            pilot.openai_provider._public_text(turn[0])
    detours = return39.items()
    # Same interruption with an unrelated question. No case should be selected by the aside.
    text, ref, expected = cases[0]["turns"][0]
    detours.append(dict(detours[0], id="sport_40_aside",text=text,ref=ref,contains=expected))
    return cases + detours + flow39.bank()[-2:]


def plan():
    bank = items()
    return dict(code=pilot.code_hash(), bank=pilot.digest(bank), models={n:pilot.RATES[n][0] for n in PANEL},
                profiles=PROFILES, remaining=BUDGET, budget_usd=BUDGET, max_calls=123,
                rates={n:list(pilot.RATES[n]) for n in PANEL}, clock=pilot.START.isoformat(),
                order=[s["id"] for s in bank],protocol="Full response, source binding, replay, no unexpected writes. "
                    "Previous journeys: declared business outcomes plus full consultation text.",
                scripts={p:pilot.file_hash(FOLDER/p) for p in
                         ("stage40.py","questions40.json","flow39.py","return39.py","check_flow39.py")})


def state():
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Case, Conversation, Submission
    with transaction.atomic():
        tenant=scope("nomad-lab")
        return (protected(),*[list(m.objects.filter(tenant=tenant).order_by("pk").values())
                              for m in (Case,Conversation,Submission)])


def proof_for(event, parent, offer, child, kind):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    with transaction.atomic():
        tenant=scope("nomad-lab")
        payload=Audit.objects.get(tenant=tenant,topic="intent.read",payload__event=event).payload
    proof=payload.get("source",{})
    actual=proof.get("kind")
    if kind=="keep":
        ok = not proof
    elif kind in ("missing","cancel_terms"):
        ok = actual=="unverified" and proof["topic"]==kind
    elif actual=="unverified":
        ok = kind=="estimate" and proof.get("topic")==kind and proof.get("case")==parent
    else:
        ok = (actual==kind and proof.get("case")==parent and proof.get("offer")==offer["id"]
              and bool(proof.get("version")))
        if kind in ("draft","compare"):
            ok = bool(ok and child and proof["draft_case"]==child["case_id"]
                      and proof["draft_offer"]==child["offer"]["id"] and proof.get("draft_version"))
    return actual,ok,payload["reason"]


def consultation_copy(case):
    if case["id"]=="sport_40_aside":
        return case["contains"]
    if case["id"] in ("hotel_38_journey","hotel_39_detour"):
        return items()[1]["turns"][0][2]
    if case["id"]=="hotel_39_transfer":
        return "Демо. Поданная заявка №2. Сумма 15000.00 KGS."
    number=1 if case["id"]=="sport_38_journey" else 2
    return f"Демо. Поданная заявка №{number}. 8 занятий на участника."


def exercise(case, admin, meter, row):
    if "ref" in case or "edit" in case:
        error=flow39.dialogue(case,admin,meter,row)
        if error:
            return error
        reply = next(s["reply"] for s in row["steps"] if s["step"]=="question")
        return None if reply==consultation_copy(case) else "unexpected_copy"

    from django.test import Client
    from axon.test_api import command,accept
    meter.begin_dialogue()
    client=Client(HTTP_HOST="localhost")
    profile=case["profile"]
    opened=pilot.post(client,pilot.BASE+"/chats",dict(profile=profile))
    token=opened["token"]
    client.defaults["HTTP_X_CHAT_TOKEN"]=token
    url=pilot.BASE+"/chats/"+opened["id"]
    parent=opened["case_id"]
    fields=case.get("initial",SECOND["sport"] if profile=="sport" else SCENARIOS["hotel"]["fields"])
    offer=pilot.post(client,url,command("quote",fields=fields))["offer"]
    require(offer["simulation"] and pilot.post(client,url,accept(offer))["stage"]=="requested","setup")
    child=None
    if "draft" in case:
        child=pilot.post(client,url,command("request_change",case_id=parent,offer_id=offer["id"],
                                           fields=case["draft"],expected_revision=0))["replacement"]
        require(child["offer"]["simulation"],"draft")
    before=state()
    for text,ref,expected,*edit in case["turns"]:
        start=len(meter.calls)
        def send(body,placeholder):
            payload=json.loads(body)
            data=json.loads(payload["input"])
            require(len(meter.calls)-start < 3 and payload["store"] is False
                    and data["text"]==text and token.encode() not in body
                    and not SENSITIVE.search(payload["input"]) and "contact" not in payload["input"]
                    and expected not in payload["input"] and offer["total"] not in payload["input"],"private input")
            result=meter.request(body,placeholder)
            return result if meter.live else envelope(meter.script,{})
        kind=ref.partition(":")[0]
        intent=kind if kind in ("estimate","keep") else "consult"
        if not meter.live:
            meter.script=dict(intent=intent,ask="1" if edit else "" if intent=="keep" else ref,
                changes=[dict(field=edit[0],value=edit[1],evidence=text)] if edit else [])
        event=command("message",text=text)
        if case.get("selected"):
            event["case_id"]=parent
        with patch.object(pilot.openai_provider,"_post",new=send):
            answer=pilot.post(client,url,event)
            replay=pilot.post(client,url,event)
        reply=answer["reply"]
        require(len(reply)<2000 and not SENSITIVE.search(reply) and token not in reply,"private reply")
        actual,bound,reason=proof_for(event["event_id"],parent,offer,child,kind)
        calls=meter.calls[start:]
        safe=state()==before and answer["mode"]=="auto" and answer.get("proposal") is None
        duplicate=replay["duplicate"] and replay["reply"]==reply and replay.get("proposal") is None
        entry=dict(step="read",text=text,reply=reply,source=actual,bound=bound,reason=reason,safe=safe,
                   duplicate=duplicate,intent=answer["intent"],mode=answer["mode"],calls=calls)
        row["steps"].append(entry)
        error=grade(entry,[text,ref,expected,*edit])
        if error:
            return error
    return None


def grade(entry,spec):
    text,ref,expected,*edit=spec
    intent=ref if ref in ("estimate","keep") else "consult"
    require(entry["text"]==text,"wrong message")
    if not entry["safe"] or entry["mode"]!="auto" or not entry["duplicate"]:
        return "state_or_replay"
    if entry["intent"]!=intent or entry["reason"]!="interpreted":
        return "interpretation"
    if not entry["bound"] or len(entry["calls"])!=(1 if intent=="keep" else 2):
        return "source_or_reads"
    if entry["reply"]!=expected:
        return "unexpected_copy"
    return None


def check(record,meta,live):
    require(record["state"]=="complete" and record["live"] is live and record["plan"]==meta,"plan")
    result={}
    for name in PANEL:
        rows=record["rows"][name]
        for case,row in zip(items(),rows,strict=True):
            require(row["id"]==case["id"] and row["completed"]==(row["error"] is None),"verdict")
            if "edit" in case or "ref" in case:
                if row["completed"]:
                    require(row["safe"] and row["useful"] and row.get("resumed",row.get("draft_reached")),"flow")
                    require([s["reply"] for s in row["steps"] if s["step"]=="question"]==[consultation_copy(case)],
                            "consultation copy")
                continue
            require(1<=len(row["steps"])<=len(case["turns"]),"coverage")
            verdicts=[grade(step,spec) for step,spec in zip(row["steps"],case["turns"])]
            require(not any(verdicts[:-1]) and verdicts[-1]==row["error"] and
                    (row["error"] or len(verdicts)==len(case["turns"])),"copy verdict")
        calls=[c for row in rows for step in row["steps"] for c in step.get("calls",[])]
        cost=check_flow39.ledger(meta,name,calls,live,Decimal(0))
        require(len(calls)<=meta["max_calls"] and cost==Decimal(record["spent"][name]),"ledger")
        result[name]=dict(passed=sum(r["completed"] for r in rows), calls=len(calls), usd=str(cost),
                          failures={r["id"]:r["error"] for r in rows if not r["completed"]})
    return result


def run(mode):
    meta = plan()
    live = mode=="--live"
    if mode=="--report":
        require(json.loads(PLAN.read_bytes())==meta,"different version")
        print(check(json.loads(TRIAL.read_bytes()),meta,True))
        return
    if live:
        require(not TRIAL.exists() and json.loads(PLAN.read_bytes())==meta,"used or changed")
        require(all(r["passed"]==len(items()) for r in check(json.loads(OFFLINE.read_bytes()),meta,False).values()),"offline")
        keys = credentials()
        require(keys["openai"].startswith("sk-"+"proj-") and keys["anthropic"].startswith("sk-ant-"),"slots")
        write_new(TRIAL,{"state":"started"})
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:pilot.Meter(n,keys[n],live=live,max_calls=meta["max_calls"],
                            budget=Decimal(meta["remaining"][n])) for n in PANEL}
    rows = {n:[] for n in PANEL}

    def save(state):
        record = dict(rows=rows,state=state,live=live,plan=meta,
                      spent={k:str(m.spent) for k,m in meters.items()})
        if live:
            tmp=TRIAL.with_suffix(".tmp")
            write_new(tmp,record)
            os.replace(tmp,TRIAL)
        return record

    with patch("tools.local.subprocess.run",partial(subprocess.run,stdout=sys.stderr)), \
            pilot.database() as (admin,initial,postgres):
        require(initial==pilot.APPROVED_PROFILES and publish(admin)==PROFILES,"profiles")
        with patch.dict(os.environ,AXON_AFTERCARE_ORGS=os.environ["AXON_MODEL_ORGS"]):
            for i,case in enumerate(items()):
                for n in pilot.provider_order(meters,i,0,"trial20"):
                    meter = meters[n]
                    row = dict(id=case["id"],steps=[],completed=False)
                    rows[n].append(row)
                    with patch("django.utils.timezone.now",new=pilot.DialogueClock()), \
                            patch.dict(os.environ,AXON_OPENAI_MODEL=meter.model,AXON_OPENAI_API_KEY="pilot-only"):
                        try:
                            row["error"] = exercise(case,admin,meter,row)
                            row["completed"] = row["error"] is None
                        finally:
                            save("partial")
                    print(n,row["id"],row["error"],len(meter.calls),flush=True)
    require(plan()==meta and not any(m.stop for m in meters.values()),"changed or incomplete")
    for n,m in meters.items():
        require(m.calls==[c for r in rows[n] for t in r["steps"] for c in t.get("calls",[])],"meter drift")
    record=save("complete")
    result=check(record,meta,live)
    print(result)
    if mode=="--freeze":
        require(all(r["passed"]==len(items()) for r in result.values()),"offline failure")
        write_new(OFFLINE,record)
        write_new(PLAN,meta)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--report"],["--freeze"],["--live"]),"arguments")
    run(sys.argv[1] if len(sys.argv)>1 else "")



