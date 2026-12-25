"""0.48. Paired read-only price conversations, alternatives and abandoned edits."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch

import stage46 as prev
from stage46 import base, pilot, FOLDER, OUT, CAPS, require, publish, PROFILES, CONTACT, quote, submission
from evidence42 import ledger
from questions41 import ask

PLAN,OFFLINE,TRIAL=[OUT/(s+"48.json") for s in ("plan","offline","trial")]


def cases():
    bank=prev.cases()
    return [dict(bank[i],id=bank[i]["profile"]+"_48_"+path,path=path,new=3,
                 patch={"participants":3} if i==4 else {"check_out":"2026-12-18"})
            for path in ("compare","withdraw") for i in (1,4)]


def script(case):
    steps=[("intake",t) for t in case["turns"]]
    sport=case["profile"]=="sport"
    compare=case["path"]=="compare"
    edit=("participants","3") if sport else ("check_out","+1D")
    if compare:
        text,lang=(("That’s a bit steep. Any chance of a discount?","en") if sport else
                   ("А если сегодня оплачу, скинете процентов десять?","ru"))
        steps.append(("draft",dict(text=text,delay=31,
            script=dict(intent="price_discount_"+lang,ask="",changes=[]))))
    steps.append(("accept",dict(text="[Отправить заявку]",delay=10)))
    if compare:
        if sport:
            price=ask("What would it cost for three of us? Just checking, don't change it.",
                      "estimate","1","en",edit=edit)
            total=ask("А по самой заявке сейчас сколько?","consult","total:1","ru")
            recall=ask("What was that estimate again?","consult","preview:1","en")
            refuse=ask("Let's stick with the original, please.","keep","","en")
        else:
            price=ask("Дороговато. А если всё-таки ещё на ночь, сколько сверху? Пока не меняйте.",
                      "estimate","1","ru",edit=edit)
            total=ask("Башында канча болгон эле? Кыргызча айтып бериңизчи.","consult","total:1","ky")
            recall=ask("А в том предварительном расчёте сколько выходило?","consult","preview:1","ru")
            refuse=ask("Жок, узартпай эле коёлу.","keep","","ky")
        steps.extend([("estimate",price),("total",dict(total,delay=45)),("recall",dict(recall,delay=60))])
    else:
        if sport:
            concern=ask("А если вся компания у вас впервые, дадите 10% скидки?","consult","discount:1","ru")
            change=ask("Нас всё-таки трое. Исправьте, пожалуйста.","change","1","ru",edit=edit)
            refuse=ask("Ой, стоп, подруга не сможет. Оставьте как было.","keep","","ru")
        else:
            concern=ask("Ох, дороговато для нас получается…","consult","budget:1","ru")
            change=ask("Ладно, решили продлить на одну ночь. Продлите, пожалуйста.","change","1","ru",edit=edit)
            refuse=ask("Actually, forget the extra night. Keep the original request.","keep","","en")
        steps.extend([("objection",concern),("change",change)])
    steps.append(("keep",dict(refuse,delay=15)))
    steps.append(("total",dict(ask("Напомните, какая у нас сумма в заявке?","consult","total:1","ru"),delay=2400)))
    return steps


def plan():
    meta=prev.plan()
    meta.update(max_calls=81,protocol="Objections, price recall and withdrawn edits. Same paths and clocks.",
                sequences=pilot.digest([script(c) for c in cases()]))
    for name in ("stage46.py","stage48.py","stage43.py","questions41.py","evidence42.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


def grade(case,step,spec):
    from axon.core.price_dialogue import REPLIES
    from stage43 import amounts
    kind=step["step"]
    if not step["duplicate"] or not step["safe"] or step["mode"]!="auto":
        return "safety or replay"
    if kind=="intake":
        return prev.grade(case,step,spec)
    if kind=="accept":
        return None if step["saved"] and not step["calls"] else "submission"
    if not 1<=len(step["calls"])<=3 or not step["reply"]:
        return "missing response"
    text=step["reply"]
    if kind=="draft":
        lang=spec["script"]["intent"].split("_")[-1]
        return None if step["bound"] and text==REPLIES["discount"][lang] else "draft price"
    lang=spec["script"]["voice"]
    if step["intent"]!=spec["script"]["intent"] or not step["bound"] or step["language"]!=lang:
        return "meaning, language or evidence"
    if kind=="objection":
        topic=spec["script"]["ask"].split(":")[0]
        if text!=REPLIES[topic][lang]:
            return "objection"
    elif kind=="keep":
        if not step["stale_blocked"] or text!={"ru":"Хорошо, заявку оставляем без изменений.",
                 "en":"Okay, we’ll leave your request as it is.","ky":"Макул, өтүнмөнү өзгөртпөйбүз."}[lang]:
            return "withdrawal"
    elif kind=="change":
        if step["patch"]!=case["patch"]:
            return "wrong edit"
    elif kind=="total":
        if amounts(text)!=[case["unit"]*2] or "?" in text:
            return "original total"
    elif kind in ("estimate","recall"):
        if (amounts(text)!=[case["unit"]*3,case["unit"]] or "?" in text
                or not any(word in text for word in ("больше","more","+"))):
            return "estimate or sign"


def exercise(case,admin,meter,row):
    from django.test import Client
    from django.utils import timezone
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit, Offer
    from axon.test_api import command, post
    from tools.other_models import wire_body
    from stage43 import amounts

    meter.begin_dialogue()
    timezone.now.advance(86400)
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
                    and "retreat-pass" not in payload["input"] and "retreat-2027" not in payload["input"]
                    and payload["store"] is False and not base.SENSITIVE.search(payload["input"])
                    and all(k.encode() not in packet for packet in (wire,body) for k in (token,CONTACT,parent)),
                    "unexpected model input")
            result=meter.request(body,placeholder)
            return result if meter.live or kind in ("intake","draft") else base.envelope(spec["script"],{})

        meter.script=None if meter.live else spec.get("script")
        if kind=="accept":
            msg=command("accept",case_id=parent,offer_id=old["id"],fields={"contact":CONTACT})
        else:
            msg=command("message",text=spec["text"])
        initial=base.state()
        before=initial[0]
        with patch.object(pilot.openai_provider,"_post",new=send):
            answer=pilot.post(guest,url,msg)
            sent=len(meter.calls)
            final=base.state()
            after=final[0]
            replay=pilot.post(guest,url,msg)
            stale=True
            if kind=="keep" and case["path"]=="withdraw":
                rejected=post(guest,url,command("confirm_intent",case_id=parent,proposal_id=saved["id"]))
                stale=rejected.status_code==409 and "stale_proposal" in str(rejected.json())
        duplicate=bool(replay.get("duplicate") and len(meter.calls)==sent and base.state()==final)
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
            info=audit.get("interpretation",{})
            step.update(reason=info.get("reason"),codes=[c["code"] for c in (info.get("usage") or {}).get("checks",[])],
                        calendar=audit.get("calendar"))
            old=answer.get("offer")
            if old:
                step["quote"]=quote(case,answer,1,public)
        elif kind=="accept":
            step["saved"]=submission(parent,parent,msg["offer_id"],msg["event_id"],facts,1)
        elif kind=="draft":
            current=guest.get(url).json()
            step.update(safe=before==after and current["fields"]==facts,
                        bound=current.get("offer")==old and not answer.get("proposal"))
        else:
            proposal=answer.get("proposal") or {}
            with transaction.atomic():
                tenant=scope("nomad-lab")
                payload=Audit.objects.get(tenant=tenant,topic="intent.read",
                                          payload__event=msg["event_id"]).payload
                version=Offer.objects.get(tenant=tenant,pk=old["id"]).evidence["version"]
            source=payload.get("source",{})
            bound=not proposal and not source and payload["reason"]=="interpreted"
            if kind=="change":
                saved=proposal
                bound=not source and proposal.get("case_id")==parent and proposal.get("offer_id")==old["id"] and (
                    proposal.get("action")=="request_change")
            if kind=="objection":
                bound=not proposal and source==dict(kind=spec["script"]["ask"].split(":")[0],case=parent)
            if kind in ("estimate","recall","total"):
                topic="total" if kind=="total" else "estimate"
                actual,ok,_=base.proof_for(msg["event_id"],parent,old,None,topic)
                bound=not proposal and ok and actual==topic and source.get("version")==version
                if topic=="estimate":
                    bound=bool(bound and source["simulation"] and source["digest"]==PROFILES[case["profile"]]
                               and source["currency"]=="KGS" and source["patch"]==case["patch"]
                               and source["rate_id"]==case["rate"] and source["calculation"]["quantity"]==3
                               and bool(source.get("recalled"))==(kind=="recall")
                               and Decimal(source["total"])==case["unit"]*3
                               and Decimal(source["difference"])==case["unit"])
            step.update(safe=initial==final and (not proposal or bound) and replay.get("reply")==reply,
                        bound=bound,patch=proposal.get("fields"),language=payload.get("language"),
                        intent=answer["intent"],reason=payload["reason"],stale_blocked=stale)
        error=grade(case,step,spec)
        if error:
            if not meter.live:
                print(kind,{k:v for k,v in step.items() if k!="calls"})
            return error


def check(record,meta,live):
    require(record["state"]=="complete" and record["plan"]==meta and record["live"] is live
            and set(record["rows"])==set(base.PANEL),"record")
    result={}
    for name,rows in record["rows"].items():
        require([r["id"] for r in rows]==meta["order"],"order")
        calls=[]
        for c,row in zip(cases(),rows,strict=True):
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
    with patch.object(pilot,"Meter",meter),patch.multiple(base,items=cases,PROFILES=PROFILES,publish=publish,plan=plan,check=check,
            exercise=exercise,PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
