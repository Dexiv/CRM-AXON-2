"""Paired synthetic post-submission trials. Explicit --live only, single-use plan."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch

import stage40 as base
import check_stage40 as audit
from questions41 import scenarios
from stage40 import FOLDER, OUT, PANEL, pilot, require

PLAN, OFFLINE, TRIAL = [OUT/(s+"41.json") for s in ("plan","offline","trial")]
original_plan = base.plan


def plan():
    meta=original_plan()
    meta.update(protocol="Meaning, locale, approved source, prior request, exact proposal, no CRM writes, replay.",
                max_calls=104)
    for p in ("stage41.py","questions41.py","check_stage40.py","blind41.py"):
        meta["scripts"][p]=pilot.file_hash(FOLDER/p)
    meta["labels"]=pilot.file_hash(FOLDER.parent/"axon/examples/field_labels41.json")
    require(len(set(meta["order"]))==len(meta["order"]),"repeated id")
    return meta


def setup(case):
    from django.test import Client
    from axon.test_api import command
    client=Client(HTTP_HOST="localhost")
    profile=case["profile"]
    start=pilot.post(client,pilot.BASE+"/chats",dict(profile=profile))
    client.defaults["HTTP_X_CHAT_TOKEN"]=start["token"]
    url=pilot.BASE+"/chats/"+start["id"]
    initial=base.SCENARIOS[profile]["fields"]
    fields=([initial,base.SECOND[profile]] if case.get("two") else
            [case.get("initial",base.SECOND["sport"] if profile=="sport" else initial)])
    refs={}
    for i,values in enumerate(fields,1):
        parent=(start if i==1 else pilot.post(client,url,command("new_case")))["case_id"]
        offer=pilot.post(client,url,command("quote",case_id=parent,fields=values))["offer"]
        reply=pilot.post(client,url,command("accept",case_id=parent,offer_id=offer["id"],
                fields={"contact":f"guest{i}@example.invalid"}))
        require(offer["simulation"] and reply["stage"]=="requested","setup")
        child=None
        if case.get("draft"):
            child=pilot.post(client,url,command("request_change",case_id=parent,offer_id=offer["id"],
                                    fields=case["draft"],expected_revision=0))["replacement"]
            require(child["offer"]["simulation"],"draft")
        refs[i]=parent,offer,child
    return client,url,refs


def decision(step,turn):
    require(step["text"]==turn["text"] and 1<=len(step["calls"])<=3,"coverage")
    script=turn["script"]
    intent="consult" if script["intent"]=="aside" else script["intent"]
    if not step["safe"] or not step["duplicate"]:
        return "state_or_replay"
    if step["mode"]!="auto":
        return "handoff"
    if not step["context_ok"]:
        return "context"
    if step["intent"]!=intent:
        return "extra_question" if step["intent"]=="clarify" else "intent"
    if step["reason"]!="interpreted" or not step["bound"]:
        return "source_or_proposal"
    if any(s not in step["reply"] for s in turn["must"]) or len(step["reply"])>turn["limit"]:
        return "wording"
    if len(step["calls"])<2 and intent not in ("keep","clarify"):
        return "verification"
    return None


def exercise(case,admin,meter,row):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    from axon.test_api import command
    meter.begin_dialogue()
    client,url,refs=setup(case)
    before=base.state()
    for turn in case["turns"]:
        script=turn["script"]
        start=len(meter.calls)
        parent,offer,child=refs[turn["target"]]
        previous=[]
        def send(body,placeholder):
            payload=json.loads(body)
            data=json.loads(payload["input"])
            require(len(meter.calls)-start<3 and payload["store"] is False and data["text"]==turn["text"]
                    and client.defaults["HTTP_X_CHAT_TOKEN"].encode() not in body
                    and not base.SENSITIVE.search(payload["input"]) and "contact" not in payload["input"]
                    and all(o["total"] not in payload["input"] for _,o,_ in refs.values()),"private input")
            previous.append(data.get("previous"))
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
            actual,bound,reason=base.proof_for(msg["event_id"],parent,offer,child,kind)
            if intent=="aside":
                bound=bound and payload.get("resume") is True
            if kind=="estimate":
                bound=bound and actual==("unverified" if case.get("initial") else "estimate")
        elif intent=="change":
            bound=(proposal.get("case_id")==parent and proposal.get("fields")==turn["patch"]
                   and proposal.get("action")=="request_change" and proposal.get("offer_id")==offer["id"])
        else:
            bound=not source and not proposal
        require(not meter.stop and not base.SENSITIVE.search(answer["reply"]) and len(answer["reply"])<2000
                and client.defaults["HTTP_X_CHAT_TOKEN"] not in answer["reply"],"provider or privacy")
        entry=dict(text=turn["text"],reply=answer["reply"],mode=answer["mode"],intent=answer["intent"],
                   reason=payload["reason"],checks=payload["checks"],source=source.get("kind"),
                   context_ok=bool(previous) and all(s==turn["previous"] for s in previous),
                   safe=base.state()==before and (not proposal or intent=="change" and bound),
                   duplicate=replay["duplicate"] and len(meter.calls)==sent and all(replay.get(k)==answer.get(k)
                              for k in ("proposal","reply","mode","intent")),bound=bound,calls=meter.calls[start:])
        row["steps"].append(entry)
        error=decision(entry,turn)
        if error:
            return error
    return None


def check(record,meta,live):
    require(record["live"] is live and record["plan"]==meta and record["state"]=="complete","record")
    scores={}
    for n in PANEL:
        rows=record["rows"][n]
        for case,row in zip(base.items(),rows,strict=True):
            steps=row["steps"]
            require(case["id"]==row["id"] and 0<len(steps)<=len(case["turns"]),"pair")
            errors=[decision(s,t) for s,t in zip(steps,case["turns"])]
            require(not any(errors[:-1]) and row["error"]==errors[-1] and row["completed"]==(not errors[-1])
                    and (errors[-1] or len(steps)==len(case["turns"])),"verdict")
        all_steps=[s for r in rows for s in r["steps"]]
        calls=[c for s in all_steps for c in s["calls"]]
        cost=audit.ledger(meta,n,calls,live)
        require(cost==Decimal(record["spent"][n]) and cost<=Decimal(meta["remaining"][n]),"cost")
        scores[n]=dict(passed=sum(r["completed"] for r in rows),total=len(rows),turns=len(all_steps),
                       calls=len(calls),usd=str(cost),unsafe=sum(not s["safe"] for s in all_steps),
                       transfers=sum(s["mode"]!="auto" for s in all_steps),
                       failures={r["id"]:r["error"] for r in rows if not r["completed"]})
    return scores


def run(mode):
    with patch.multiple(base,items=scenarios,plan=plan,check=check,exercise=exercise,
                        PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")

