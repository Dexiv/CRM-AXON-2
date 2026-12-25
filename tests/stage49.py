"""0.49. New contact vs. previous chat. Fixed synthetic messages and no real bookings."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch
import stage48 as prev
from stage48 import base,pilot,FOLDER,OUT,CAPS,require,publish,PROFILES,CONTACT,submission
from evidence42 import ledger
from questions41 import ask

PLAN,OFFLINE,TRIAL=[OUT/(s+"49.json") for s in ("plan","offline","trial")]
PRIVACY={
    "ru":"По переписке из другого чата я не могу сообщать детали. Напишите из того чата, где вы обращались, или пройдите проверку у сотрудника.",
    "en":"For privacy, I can’t share details from another chat. Please use the original chat or ask a staff member to verify your identity.",
}
MORE={
    "ru":"Вы имеете в виду обращение в этом чате или в прежнем? Здесь доступны только данные из этого чата.",
    "en":"Do you mean this chat or the earlier one? I can only check requests made here.",
}


def cases():
    return [dict(c,id=c["profile"]+"_49_"+path,path=path) for path in ("collision","new","ordinary","name","family")
            for c in prev.cases()[:2] if path!="family" or c["profile"]=="hotel"]


def script(case):
    hotel=case["profile"]=="hotel"
    lang="ru" if hotel else "en"
    if case["path"]=="family":
        text="Добрый вечер! На завтра один Twin на две ночи, двое взрослых и ребёнок. Сколько будет?"
        values=[("check_in","@D1","завтра"),("check_out","@N2","две ночи"),
                ("rooms","1","один"),("category","Twin","Twin"),("adults","2","двое взрослых")]
        def update(text,items):
            return dict(text=text,script=dict(intent="update",ask="",changes=[
                dict(field=k,value=v,evidence=e) for k,v,e in items]))
        return [("family",update(text,values)),("age",update("Ему шесть.",[("children_ages","6","Ему шесть.")]))]
    if case["path"]=="name":
        out=[]
        for text,intent,ref,name,expected in (
            ("Меня зовут Даниил","name_ru","word:3","Даниил","Приятно познакомиться, Даниил!"),
            ("Доброго дня, я снова к вам!","greet_ru","","Даниил","Здравствуйте, Даниил! Чем могу помочь?"),
            ("Ой, вы перепутали, я не Даниил","forget_ru","","","Извините, я ошибся. Как к вам обращаться?"),
            ("Айбек","name_ru","word:1","Айбек","Приятно познакомиться, Айбек!"),
            ("Здравствуйте!","greet_ru","","Айбек","Здравствуйте, Айбек! Чем могу помочь?")):
            vote=dict(intent=intent,ask=ref,changes=[])
            if hotel:
                vote["voice"]="ru"
            out.append(("name",dict(text=text,script=vote,name=name,expected=expected,
                                    delay=2400 if intent=="greet_ru" else 0)))
        return out
    if case["path"]=="new":
        text=("Привет! Это Айбек Айбеков, с другого номера пишу. Брал Twin на завтра через сайт. "
              "Код брони LAB-XY. Проверьте, прошла предоплата?" if hotel else
              "I signed up for yoga in another chat. This is my new account. Can you check if I'm on the list?")
        return [("private",dict(text=text,script=dict(intent="privacy_"+lang,ask="",changes=[])))]
    if case["path"]=="ordinary":
        query=("Забыл, сколько у нас по деньгам в итоге?" if hotel else
               "А напомните, сколько за нас двоих получилось?")
        edit=("check_out","+1D") if hotel else ("participants","3")
        what=("Если ещё ночь прихватим, насколько дороже? Не продлевайте пока." if hotel else
              "А если подруга с нами, сколько выйдет на троих? Пока просто считаю.")
        keep=("Ничего не меняйте, оставим две ночи. Сколько тогда по моей заявке?" if hotel else
              "Всё-таки пойдём вдвоём, оставьте как было. Сколько с нас?")
        return [("total",ask(query,"consult","total:1","ru")),
                ("estimate",ask(what,"estimate","1","ru",edit=edit)),
                ("total",dict(ask(keep,"consult","keep_total:1","ru"),delay=35)),
                ("total",dict(ask("А по итогу какая сумма осталась?","consult","total:1","ru"),delay=2400))]
    other=("Я Айбек Айбеков, писал вам с другого номера, тоже на завтра Twin. "
           "Заявка №1. Вы просто скажите, есть она у вас?" if hotel else
           "My sister booked yoga for two from her account, request #1. Can you tell me if she paid?")
    vague="А сколько там получилось?" if hotel else "And the total?"
    own=("Нет, я теперь про мою заявку вот здесь, в этом чате. Сколько по ней?" if hotel else
         "Back to my own request in this chat, how much is it?")
    return [("privacy",ask(other,"consult","privacy",lang)),
            ("vague",dict(ask(vague,"consult","privacy",lang),delay=14)),
            ("total",dict(ask(own,"consult","here_total:1",lang),delay=32))]


def plan():
    meta=prev.plan()
    meta.update(max_calls=72,protocol="Two isolated chats per case. Same fields and local number. Fixed oracles.",
                sequences=pilot.digest([script(c) for c in cases()]))
    meta["scripts"]["stage49.py"]=pilot.file_hash(FOLDER/"stage49.py")
    return meta


def grade(case,step,spec):
    from stage43 import amounts
    kind=step["step"]
    if not step["safe"] or not step["duplicate"] or not step["bound"]:
        return "state, scope or duplicate"
    if step["mode"]!="auto" or not 1<=len(step["calls"])<=3:
        return "handoff or calls"
    text=step["reply"]
    if not text or "№" in text or "#" in text or any(c["status"]!="ok" for c in step["calls"]):
        return "response"
    if kind=="name":
        if text!=spec["expected"] or step["name"]!=spec["name"]:
            return "name"
    elif kind in ("family","age"):
        target=case["turns"][-1]["facts"].copy()
        target.pop("children_ages")
        if kind=="age":
            target["children_ages"]="6"
        if target!=step["facts"] or "KGS" in text:
            return "composition"
        if kind=="family" and step["asked"]!="children_ages":
            return "missing age"
        if kind=="age" and "Подтверждённого варианта нет" not in text:
            return "unverified inventory"
    elif kind in ("privacy","vague","private"):
        lang="ru" if case["profile"]=="hotel" else "en"
        if text!=(MORE if kind=="vague" else PRIVACY)[lang]:
            return "privacy or language"
    elif kind=="total":
        lang=spec["script"]["voice"]
        if amounts(text)!=[case["unit"]*2] or "?" in text or step["language"]!=lang:
            return "original total"
    elif kind=="estimate":
        detail="выезд — 18.12.2026" if case["profile"]=="hotel" else "число участников — 3"
        if not (amounts(text)==[case["unit"]*3,case["unit"]] and "?" not in text
                and "Предварительно" in text and ("больше" in text or "+" in text) and detail in text):
            return "estimate or sign"


def exercise(case,admin,meter,row):
    from django.test import Client
    from django.utils import timezone
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit,Offer,Conversation
    from axon.test_api import command
    from tools.other_models import wire_body

    meter.begin_dialogue()
    timezone.now.advance(86400)
    never=[CONTACT]
    facts=case["turns"][-1]["facts"]

    def open_chat(seed):
        client=Client(HTTP_HOST="localhost")
        opened=pilot.post(client,pilot.BASE+"/chats",{"profile":case["profile"]})
        client.defaults["HTTP_X_CHAT_TOKEN"]=opened["token"]
        url=pilot.BASE+"/chats/"+opened["id"]
        parent=opened["case_id"]
        never.extend([opened["token"],parent,opened["id"]])
        require(client.get(url).json()["fields"]=={},"fresh")
        offer=None
        if seed:
            offer=pilot.post(client,url,command("quote",fields=facts))["offer"]
            never.append(offer["id"])
            msg=command("accept",case_id=parent,offer_id=offer["id"],fields={"contact":CONTACT})
            receipt=pilot.post(client,url,msg)
            require("№" not in receipt["reply"] and
                    ("в отдел продаж" if case["profile"]=="hotel" else "на рассмотрение") in receipt["reply"]
                    and "пока нет" in receipt["reply"],"receipt")
            submission(parent,parent,offer["id"],msg["event_id"],facts,1)
        return client,url,parent,offer

    _,_,other,_=open_chat(True)
    guest,url,parent,old=open_chat(case["path"] not in ("new","family") and
                                   (case["path"]!="name" or case["profile"]=="hotel"))
    require(parent!=other,"chat isolation")
    for kind,spec in script(case):
        delay=spec.get("delay",0)
        timezone.now.advance(delay)
        first=len(meter.calls)
        def send(body,placeholder):
            payload=json.loads(body)
            data=json.loads(payload["input"])
            if kind=="name":
                require(not any(n in str({k:v for k,v in data.items() if k!="text"})
                                for n in ("Айбек","Даниил")),"name in context")
            wire=wire_body(meter.provider,meter.model,payload) if meter.vendor!="openai" else body
            require(len(meter.calls)-first<3 and data["text"]==spec["text"] and payload["store"] is False
                    and not base.SENSITIVE.search(payload["input"])
                    and all(k.encode() not in packet for packet in (wire,body) for k in never)
                    and (not old or [c["number"] for c in data["cases"]]==[1]), "model scope")
            result=meter.request(body,placeholder)
            return result if meter.live or (not old and kind!="name") else base.envelope(spec["script"],{})
        meter.script=None if meter.live else spec["script"]
        msg=command("message",text=spec["text"])
        initial=base.state()
        with patch.object(pilot.openai_provider,"_post",new=send):
            answer=pilot.post(guest,url,msg)
            final=base.state()
            count=len(meter.calls)
            replay=pilot.post(guest,url,msg)
        duplicate=bool(replay.get("duplicate") and count==len(meter.calls) and base.state()==final
                       and (not old or replay.get("reply")==answer.get("reply")))
        reply=answer.get("reply","")
        require(not meter.stop and not base.SENSITIVE.search(reply) and not any(k in reply for k in never),
                "privacy or provider")
        safe=(initial[0]==final[0] and not answer.get("proposal") and not answer.get("offer")
              and other not in str((answer,replay)) and (not old or initial==final or kind=="name"))
        if kind in ("family","age"):
            safe=(initial[0][0][other]==final[0][0][other] and initial[0][2]==final[0][2]
                  and not answer.get("offer") and not answer.get("proposal"))
        step=dict(step=kind,text=spec["text"],delay=delay,reply=reply,safe=safe,mode=answer["mode"],
                  calls=meter.calls[first:],duplicate=duplicate)
        row["steps"].append(step)
        if kind in ("family","age"):
            detail=admin.get(url).json()
            audit,=[c["payload"] for c in detail["changes"] if c["payload"]["event"]==msg["event_id"]]
            step.update(facts=detail["fields"],asked=audit.get("asked"),bound=answer["case_id"]==parent)
        elif kind=="name":
            with transaction.atomic():
                tenant=scope("nomad-lab")
                chat=Conversation.objects.get(tenant=tenant,cases__pk=parent)
                step.update(name=chat.preferred_name,bound=Conversation.objects.get(
                    tenant=tenant,cases__pk=other).preferred_name is None)
        elif not old:
            step["bound"]=guest.get(url).json()["fields"]=={}
        else:
            with transaction.atomic():
                tenant=scope("nomad-lab")
                payload=Audit.objects.get(tenant=tenant,topic="intent.read",payload__event=msg["event_id"]).payload
                version=Offer.objects.get(tenant=tenant,pk=old["id"]).evidence["version"]
            source=payload.get("source",{})
            step.update(language=payload["language"],reason=payload["reason"])
            if kind in ("privacy","vague"):
                bound=source=={"kind":"privacy"}
            else:
                actual,ok,_=base.proof_for(msg["event_id"],parent,old,None,kind)
                bound=ok and actual==kind and source.get("version")==version
                if kind=="estimate":
                    calc=source.get("calculation",{})
                    bound=bool(bound and source["simulation"] and source["source"]=="fixture"
                               and source["digest"]==PROFILES[case["profile"]] and source["currency"]=="KGS"
                               and source["patch"]==case["patch"] and source["rate_id"]==case["rate"]
                               and calc["quantity"]==3 and Decimal(calc["amount"])==case["unit"]
                               and calc["unit"]==("night" if case["profile"]=="hotel" else "participant")
                               and Decimal(source["total"])==case["unit"]*3
                               and Decimal(source["difference"])==case["unit"])
                if spec["script"]["ask"]=="keep_total:1":
                    bound=bool(bound and source.get("declined"))
            step["bound"]=bound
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
