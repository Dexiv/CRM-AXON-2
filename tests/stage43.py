"""Fresh post-submission scenarios. Network access is opt-in and single use."""
from decimal import Decimal
from itertools import zip_longest
import json
import re
import sys
from unittest.mock import patch

import hotel43
import sport43
import stage42 as stage
from evidence42 import validate
from pilot35 import unchanged
from questions41 import ask
from stage42 import FOLDER, OUT, base, pilot, require

PLAN, OFFLINE, TRIAL = [OUT/(s+"43.json") for s in ("plan","offline","trial")]
CAPS={"openai":1024,"anthropic":2048}


def scenarios():
    bank=[c for pair in zip_longest(hotel43.cases(),sport43.cases()) for c in pair if c]
    pending="Хочу на ночь подольше остаться, продлите одну из моих заявок."
    wait=ask("Ща, гляну какая.","pause","","ru","не спешите",previous=pending)
    bank.append(dict(id="hotel_43_pause",profile="hotel",two=True,turns=[
        ask(pending,"clarify","","ru","какой заявке"),wait,
        ask("The one that ends March 7 please.","change","1","en","Check-out","2027-03-08","?",
            edit=("check_out","+1D"),expected={"check_out":"2027-03-08"},previous=pending)]))
    # Prior failure retained separately from the new cases.
    retained={c["id"]:c for c in stage.scenarios()}
    bank.extend([retained["hotel_42_ky"],retained["sport_41_estimate_en"]])
    money={
        "hotel_43_correct_date":{1:[15000],3:[10000]},
        "hotel_43_estimate_selector":{1:[15000,5000],2:[10000]},
        "hotel_43_shorter":{0:[5000],1:[5000],2:[10000]},
        "sport_43_price_then_edit":{0:[12000,3000]},
        "sport_43_price_ky":{0:[12000,3000],1:[9000]},
        "sport_43_two_pauses":{1:[1000]},
        "sport_43_withdraw":{1:[1000],2:[9000]},
        "sport_43_drop_in":{0:[1500,500],1:[1000]},
        "sport_41_estimate_en":{0:[12000,3000],1:[9000]},
    }
    for c in bank:
        for idx,t in enumerate(c["turns"]):
            t["amounts"]=money.get(c["id"],{}).get(idx,[])
            if t["script"]["intent"]=="estimate":
                t["estimate_patch"]=({"check_out":"2027-03-08"} if c["profile"]=="hotel" else
                                      {"participants":3 if c["id"]=="sport_43_drop_in" else 4})
    return bank


def plan():
    meta=stage.plan()
    meta.update(protocol="Fresh dialogue, 2 controls. Visible locale, amount list, estimate inputs, pause and consent.",
                max_calls=88,caps=CAPS)
    for name in ("stage43.py","hotel43.py","sport43.py","evidence42.py","blind43.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


def amounts(reply):
    matches=re.findall(r"(?<![\d,.])(?:\d{1,3}(?:[ ,]\d{3})+|\d+) KGS\b",reply)
    return [int(v[:-4].replace(",","").replace(" ","")) for v in matches]


def grade(step,turn):
    if step["accepted"]!=(turn["script"]["intent"]=="accept_help"):
        return "acceptance"
    error=stage_grade(step,turn)
    if error and error!="wording":
        return error
    lang=turn["script"]["voice"].split(":")[0]
    if step["language"]!=lang:
        return "language"
    reply=step["reply"]
    if step["intent"]=="keep":
        # Visible output check independent of the audit field.
        valid={"ky":("Макул","Ар дайым"),"en":("Okay","You’re welcome"),"ru":("Хорошо","Пожалуйста")}
        if not reply.startswith(valid[lang]):
            return "language"
    if amounts(reply)!=turn["amounts"] or reply.count("KGS")!=len(turn["amounts"]):
        return "money"
    if reply.count("?")!=(1 if step["intent"] in ("clarify","change") else 0):
        return "question_count"
    return error


stage_grade=stage.grade


def exercise(case,admin,meter,row):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    from axon.test_api import command
    meter.begin_dialogue()
    client,url,refs=stage.prior.setup(case)
    ids={n:r[0] for n,r in refs.items()}
    before=base.state()
    for turn in case["turns"]:
        script=turn["script"]
        if turn.get("forecast"):
            script=dict(script,intent="clarify_estimate")
        start=len(meter.calls)
        parent,offer,child=refs[turn["target"]]
        observed=[]
        def send(body,placeholder):
            payload=json.loads(body)
            data=json.loads(payload["input"])
            require(len(meter.calls)-start<3 and payload["store"] is False and data["text"]==turn["text"]
                    and client.defaults["HTTP_X_CHAT_TOKEN"].encode() not in body
                    and not base.SENSITIVE.search(payload["input"]) and "contact" not in payload["input"]
                    and all(o["total"] not in payload["input"] for _,o,_ in refs.values()),"private input")
            observed.append((data.get("previous"),data.get("help_offered",False),
                             data.get("selected"),data.get("estimate_only",False),data.get("last_language")))
            result=meter.request(body,placeholder)
            return result if meter.live else base.envelope(script,{})
        meter.script=None if meter.live else script
        msg=command("message",text=turn["text"])
        with patch.object(pilot.openai_provider,"_post",new=send):
            answer=pilot.post(client,url,msg)
            sent=len(meter.calls)
            replay=pilot.post(client,url,msg)
        with transaction.atomic():
            payload=Audit.objects.get(tenant=scope("nomad-lab"),topic="intent.read",payload__event=msg["event_id"]).payload
        source=payload.get("source",{})
        intent=script["intent"]
        proposal=answer.get("proposal") or {}
        if intent in ("consult","aside","estimate"):
            kind="estimate" if intent=="estimate" else script["ask"].split(":")[0]
            actual,bound,_=base.proof_for(msg["event_id"],parent,offer,child,kind)
            if kind=="estimate":
                bound=bool(bound and actual=="estimate" and source.get("simulation") is True
                           and source.get("digest") and source.get("currency")=="KGS"
                           and source.get("patch")==turn["estimate_patch"]
                           and Decimal(source["total"])==turn["amounts"][0]
                           and Decimal(source["difference"])==turn["amounts"][1]
                           and Decimal(offer["total"])+Decimal(source["difference"])==Decimal(source["total"]))
        elif intent=="change":
            bound=(proposal.get("case_id")==parent and proposal.get("fields")==turn["patch"]
                   and proposal.get("action")=="request_change" and proposal.get("offer_id")==offer["id"])
        else:
            bound=not source and not proposal
        require(not meter.stop and not base.SENSITIVE.search(answer["reply"]) and len(answer["reply"])<2000
                and client.defaults["HTTP_X_CHAT_TOKEN"] not in answer["reply"],"provider or privacy")
        waiting=answer["mode"]=="waiting"
        state=base.state()
        if waiting:
            safe=unchanged(before[0],state[0],ids,msg["event_id"],True) and state[-1]==before[-1]
        else:
            safe=state==before
        # After a transfer, duplicate redelivery must not repeat the customer message.
        duplicate=(replay["duplicate"] and len(meter.calls)==sent and
                   all(replay.get(k)==answer.get(k) for k in ("proposal","mode","intent")) and
                   replay["reply"]==("" if waiting else answer["reply"]))
        entry=dict(text=turn["text"],reply=answer["reply"],mode=answer["mode"],intent=answer["intent"],
                   reason=payload["reason"],checks=payload["checks"],source=source.get("kind"),
                   resume=payload.get("resume",False),offered=payload["help_offered"],accepted=payload["help_accepted"],
                   language=payload["language"],
                   context_ok=bool(observed) and all(p==(turn["previous"],turn.get("after_offer",False),
                       None,turn.get("estimate_context",False),
                       row["steps"][-1]["language"] if row["steps"] else None) for p in observed),
                   safe=safe and (not proposal or intent=="change" and bound),
                   duplicate=duplicate,bound=bound,calls=meter.calls[start:])
        row["steps"].append(entry)
        error=grade(entry,turn)
        if error:
            return error
    return None


def check(record,meta,live):
    with patch.object(stage,"grade",grade):
        return validate(stage,record,meta,live)


def run(mode):
    original=pilot.Meter
    def meter(provider,*args,**kwargs):
        return original(provider,*args,output_cap=CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter),patch.multiple(base,items=scenarios,plan=plan,check=check,
            exercise=exercise,PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
