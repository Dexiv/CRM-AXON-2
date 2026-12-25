"""Paired end-to-end pilot with isolated PostgreSQL. Model network only via --live."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch

import stage40 as base
from stage40 import FOLDER, OUT, pilot, require
from evidence42 import ledger
from journey44 import scenarios

PLAN, OFFLINE, TRIAL = [OUT/(s+"44.json") for s in ("plan","offline","trial")]
CAPS = {"openai":1024,"anthropic":2048}
original_plan = base.plan
CONTACT = "only-local-44@example.invalid"


def plan():
    meta = original_plan()
    meta.update(protocol="Empty chat through two explicit consents, or unknown reference with no effect.",
                max_calls=66, caps=CAPS)
    for name in ("stage44.py","journey44.py","questions41.py","evidence42.py","pilot35.py",
                 "pilot36.py","flow38.py","check_stage40.py","stage43.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


def quote(case, result, number, expected):
    from axon.models import Offer, Operation
    from axon.channels.http import scope
    from django.db import transaction
    from django.utils import timezone
    offer = result["offer"]
    with transaction.atomic():
        tenant = scope("nomad-lab")
        record = Offer.objects.get(tenant=tenant,pk=offer["id"],case_id=result["case_id"])
        proof = record.evidence
        calc = proof["calculation"]
        require(record.case.number==number and record.expires_at>timezone.now()
                and not Operation.objects.filter(case=record.case).exists()
                and proof["item"]["total"]==offer["total"]==str(record.total)
                and offer["currency"]==record.currency=="KGS" and offer["simulation"]
                and proof["source"]=="fixture" and proof["version"] and proof["digest"]
                and calc==offer["calculation"] and offer["rate_id"]==proof["rate_id"]
                and record.case.fields==expected and proof["item"]["terms"].rstrip(".") in result["reply"],
                "price source or premature submission")
        return dict(number=number, facts=expected, rate=proof["rate_id"], amount=calc["amount"],
                    quantity=calc["quantity"], unit=calc["unit"], total=offer["total"],
                    currency=offer["currency"], source=proof["source"], digest=proof["digest"])


def submission(parent, case_id, oid, event, facts, number):
    from axon.channels.http import scope
    from axon.models import Aftercare, Case, CaseEvent, Operation, Outbox
    from django.db import transaction
    with transaction.atomic():
        tenant = scope("nomad-lab")
        case = Case.objects.get(tenant=tenant,pk=case_id,number=number)
        chat = case.conversation
        op = Operation.objects.get(tenant=tenant,case=case)
        consent = CaseEvent.objects.get(case=case,kind="consent")
        receipt = Outbox.objects.get(tenant=tenant,conversation=chat,topic="case.changed",
                                     event_key=op.action_key)
        require(case.fields==facts|{"contact":CONTACT} and op.action_key==f"{chat.pk}/{event}"
                and str(op.offer_id)==oid and op.offer.case_id==case.pk and str(case.pk)==op.receipt
                and consent.payload=={"offer_id":oid} and consent.event_id==event+"/consent"
                and receipt.payload["revision"]==consent.seq and receipt.payload["case"]==str(case.pk)
                and receipt.payload["action"]=="accept" and receipt.payload["event"]==event
                and Operation.objects.filter(case__conversation=chat).count()==number, "consent binding")
        history = list(Aftercare.objects.filter(case_id=parent).order_by("revision"))
        if number==2:
            require(all(str(r.replacement_id)==case_id and r.case.conversation_id==chat.pk for r in history),
                    "parent link")
        return dict(number=number,stage=case.stage,operation=op.kind,state=op.state,
                    history=[r.state for r in history],consent=True,receipt=True)


def script(case):
    steps = [("intake",t) for t in case["turns"]]+[("accept",{"text":"[Отправить заявку]"})]
    if case["question"]:
        steps.append(("question",case["question"]))
    steps.append(("edit",case["edit"]))
    if case["recover"]:
        steps.append(("question",case["recover"]))
    if case["new"]:
        steps.extend([("confirm_intent",{"text":"[Подготовить новый расчёт]"}),
                      ("submit",{"text":"[Отправить изменение с тем же контактом]"})])
    return steps


def grade(c, step, spec):
    kind, reply = step["step"],step["reply"]
    if not step["duplicate"] or not step["safe"]:
        return "state"
    if not reply or step["mode"]!="auto":
        return "handoff_or_empty"
    if kind=="edit" and not c["new"]:
        if step["calls"] or step["reason"]!="case_scope" or "Проверьте номер" not in reply:
            return "scope"
    elif "script" in spec:
        if not step["calls"] or any(x["status"]!="ok" for x in step["calls"]):
            return "transport"
    elif step["calls"]:
        return "unexpected_call"
    if kind=="intake":
        if spec["facts"]!=step["facts"]:
            return "facts"
        if spec["missing"]:
            if step["asked"] not in spec["missing"] or step.get("quote") or "KGS" in reply or reply.count("?")!=1:
                return "missing"
            return
        if step["asked"]:
            return "extra_question"
    if kind in ("intake","confirm_intent"):
        q=step.get("quote")
        num=1 if kind=="intake" else 2
        qty=c["quantity"] if num==1 else c["new"]
        unit="night" if c["profile"]=="hotel" else "participant"
        expected=c["turns"][-1]["facts"] | ({} if num==1 else c["patch"])
        label = format(c["unit"]*qty,",").replace(",", " ")
        if not q or q["facts"]!=expected or q["number"]!=num or q["rate"]!=c["rate"] or q["digest"]!=base.PROFILES[c["profile"]] or (
                q["quantity"]!=qty or q["unit"]!=unit or Decimal(q["amount"])!=c["unit"]
                or Decimal(q["total"])!=c["unit"]*qty or q["currency"]!="KGS" or q["source"]!="fixture"
                or f"Итого {label} KGS." not in reply or "?" in reply
                or ("отправку заявки" if num==1 else "изменения на рассмотрение") not in reply):
            return "quote"
    elif kind in ("accept","submit"):
        first=kind=="accept"
        if step["saved"]!=dict(number=1 if first else 2,stage="requested",operation="request",
                state="succeeded",consent=True,receipt=True,history=[] if first else ["draft","pending"]):
            return "submission"
        if "на рассмотрение" not in reply or ("пока нет" if first else "Пока действует исходная заявка") not in reply:
            return "status"
    else:
        intent=spec["script"]["intent"]
        if step["intent"]!=intent or not step["bound"]:
            return "wrong_reference"
        if kind=="question":
            preview=intent=="estimate"
            amounts = ([c["unit"]*c["new"], c["unit"]*abs(c["new"]-c["quantity"])] if preview
                       else [c["unit"]*c["quantity"]])
            if step["amounts"]!=amounts or "?" in reply or reply.count("KGS")!=len(amounts):
                return "amount"
        elif c["new"]:
            if step["patch"]!=c["patch"] or reply.count("?")!=1 or str(next(iter(c["patch"].values()))) not in reply:
                return "edit"
        elif "KGS" in reply or step["patch"]:
            return "number"
    return None


def exercise(case,admin,meter,row):
    from django.test import Client
    from django.utils import timezone
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    from axon.test_api import command
    from tools.other_models import wire_body
    from stage43 import amounts

    meter.begin_dialogue()
    guest = Client(HTTP_HOST="localhost")
    opened = pilot.post(guest,pilot.BASE+"/chats",{"profile":case["profile"]})
    token=opened["token"]
    guest.defaults["HTTP_X_CHAT_TOKEN"]=token
    url=pilot.BASE+"/chats/"+opened["id"]
    parent=opened["case_id"]
    require(guest.get(url).json()["fields"]=={},"seeded")
    facts=case["turns"][-1]["facts"]
    for kind,spec in script(case):
        delay=spec.get("delay",0)
        if delay:
            timezone.now.advance(delay)
        first=len(meter.calls)
        def send(body,placeholder):
            payload=json.loads(body)
            data=json.loads(payload["input"])
            wire=wire_body(meter.provider,meter.model,payload) if meter.vendor!="openai" else body
            require("script" in spec and len(meter.calls)-first<3 and data["text"]==spec["text"]
                    and payload["store"] is False and not base.SENSITIVE.search(payload["input"])
                    and all(k.encode() not in packet for packet in (wire,body) for k in (token,CONTACT,parent)),
                    "unexpected model input")
            result=meter.request(body,placeholder)
            return result if meter.live or kind=="intake" else base.envelope(spec["script"],{})

        meter.script=None if meter.live else spec.get("script")
        if kind=="accept":
            msg=command("accept",case_id=parent,offer_id=old["id"],fields={"contact":CONTACT})
        elif kind=="confirm_intent":
            msg=command(kind,case_id=parent,proposal_id=proposal["id"])
        elif kind=="submit":
            msg=command("accept",case_id=child,offer_id=new["id"],reuse_contact=True)
        else:
            msg=command("message",text=spec["text"])
        before=base.protected()
        with patch.object(pilot.openai_provider,"_post",new=send):
            answer=pilot.post(guest,url,msg)
            sent=len(meter.calls)
            after=base.protected()
            replay=pilot.post(guest,url,msg)
        duplicate=bool(replay.get("duplicate") and len(meter.calls)==sent and base.protected()==after)
        visible=answer.get("replacement",answer)
        reply=visible.get("reply","")
        require(not meter.stop and not base.SENSITIVE.search(reply) and token not in reply and len(reply)<2000,
                "privacy or provider")
        step=dict(step=kind,text=spec["text"],reply=reply,delay=delay,calls=meter.calls[first:],
                  duplicate=duplicate,safe=True,mode=visible.get("mode","auto"))
        row["steps"].append(step)
        if kind=="intake":
            state=admin.get(url).json()
            audit,=[c["payload"] for c in state["changes"] if c["payload"]["event"]==msg["event_id"]]
            public=state["fields"]
            require("contact" not in public,"private facts")
            step.update(facts=public,asked=audit.get("asked"),mode=state["mode"],
                        safe=before[2][2:]==after[2][2:] and answer["case_id"]==parent)
            old=answer.get("offer")
            if old:
                step["quote"]=quote(case,answer,1,public)
        elif kind in ("accept","submit"):
            is_first=kind=="accept"
            step["saved"]=submission(parent,parent if is_first else child,msg["offer_id"],msg["event_id"],
                                      facts if is_first else facts|case["patch"],1 if is_first else 2)
            if is_first:
                original=after[0][parent]
            else:
                step["safe"]=after[0][parent]==original
        elif kind=="confirm_intent":
            link=answer["aftercare"]
            child=link["replacement_case_id"]
            new=visible.get("offer")
            step["safe"]=(child==visible["case_id"] and child!=parent and link["state"]=="draft"
                          and after[0][parent]==original and before[2][2]==after[2][2]
                          and replay["replacement_case_id"]==child)
            if new:
                step["quote"]=quote(case,visible,2,facts|case["patch"])
        else:
            proposal=answer.get("proposal") or {}
            with transaction.atomic():
                payload=Audit.objects.get(tenant=scope("nomad-lab"),topic="intent.read",
                                          payload__event=msg["event_id"]).payload
            source=payload.get("source",{})
            bound=not proposal and not source
            if kind=="question":
                expected="estimate" if spec["script"]["intent"]=="estimate" else "total"
                actual,bound,_=base.proof_for(msg["event_id"],parent,old,None,expected)
                bound=bound and actual==expected and not proposal
                if expected=="estimate":
                    bound=bool(bound and source["simulation"] and source["digest"] and source["currency"]=="KGS"
                               and source["patch"]==case["patch"] and source["rate_id"]==case["rate"]
                               and Decimal(source["total"])==case["unit"]*case["new"]
                               and Decimal(source["difference"])==Decimal(source["total"])-Decimal(old["total"]))
            elif case["new"]:
                bound=proposal.get("case_id")==parent and proposal.get("offer_id")==old["id"] and (
                    proposal.get("action")=="request_change")
            step.update(safe=before==after and (not proposal or bound),bound=bound,patch=proposal.get("fields"),
                        amounts=amounts(reply),intent=answer["intent"],reason=payload["reason"])
        error=grade(case,step,spec)
        if error:
            if not meter.live:
                print(kind,step)
            return error


def check(record,meta,live):
    require(record["state"]=="complete" and record["plan"]==meta and record["live"] is live
            and set(record["rows"])==set(base.PANEL),"record")
    result={}
    for name,rows in record["rows"].items():
        require([r["id"] for r in rows]==meta["order"],"order")
        calls=[]
        for c,row in zip(scenarios(),rows,strict=True):
            expected=script(c)
            steps=row["steps"]
            require(0<len(steps)<=len(expected),"turns")
            error=None
            for step,(kind,spec) in zip(steps,expected):
                require(not error and step["step"]==kind and step["text"]==spec["text"]
                        and step["delay"]==spec.get("delay",0),"turn sequence")
                calls.extend(step["calls"])
                error=grade(c,step,spec)
            require((error or len(steps)==len(expected)) and error==row["error"]
                    and row["completed"] is (error is None),"result")
        cost=ledger(meta,name,calls,live)
        require(cost==Decimal(record["spent"][name]),"cost")
        result[name]=dict(passed=sum(r["completed"] for r in rows),calls=len(calls),usd=str(cost))
    return result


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
