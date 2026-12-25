"""0.46. Two-model paired HTTP trial with synthetic clocks and independently checked state."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch

import stage45 as prev
from stage45 import prior, base, pilot, FOLDER, OUT, CAPS, require
from evidence42 import ledger
from journey44 import intake
from questions41 import ask
from long46 import evaluate
from visible45 import visible

PLAN,OFFLINE,TRIAL=[OUT/(s+"46.json") for s in ("plan","offline","trial")]
FILE=FOLDER.parent/"axon/examples/calendar46.json"
ordinary_grade=prior.grade
oldscript=prior.script


def publish(admin):
    hashes=prev.publish(admin)
    require(hashes==prev.PROFILES,"prior config")
    endpoint=pilot.BASE+"/profiles/hotel"
    cfg=admin.get(endpoint).json()["config"]
    cfg["assistant"]["calendar"]=json.loads(FILE.read_bytes())
    cfg["assistant"]["questions"].update(
            check_out="Когда планируете выехать или на сколько ночей остановитесь?",
            category="Какую категорию вы рассматриваете?")
    pilot.post(admin,endpoint,dict(action="save",revision=6,config=cfg))
    pilot.post(admin,endpoint,dict(action="publish",revision=7))
    require(admin.get(endpoint).json()["config"]==cfg,"published")
    hashes["hotel"]=pilot.digest(cfg)
    return hashes

PROFILES=dict(prev.PROFILES,hotel="7e9cfdb45f34b6c8423f50fe66f10e6ec5d730c6a46f5f2bc5ef2fa4f046f707")
from stage44 import CONTACT,quote,submission


def cases():
    def turn(text, state, askable, *changes, delay=0, must=()):
        return dict(text=text,facts=state,missing=askable,delay=delay,must=list(must),
                    script=dict(intent="update",ask="",changes=[
                        dict(field=k,value=v,evidence=q) for k,v,q in changes]))
    c,d="check_in","check_out"
    full=dict(rooms=1,category="Twin",adults=2,children_ages="none")
    room=dict(category="Twin")
    weekend=dict(room,check_in="2026-12-19",check_out="2026-12-21")
    trip=dict(full,check_in="2026-12-19",check_out="2026-12-21")
    long=[
        turn("Привет! Увидел на сайте новогодний пакет, а когда он у вас?",{},[c],
             (c,"@event.new_year","новогодний пакет"),must=["31.12.2026","1, 2 или 4"]),
        turn("Ага, поздновато. А на этих выходных? Хотим Twin.",room,[c],
             (c,"@weekend0","на этих выходных"),("category","Twin","Twin"),
             must=["19.12.2026","20.12.2026"],delay=210),
        turn("В субботу заедем, на две ночи.",weekend,["rooms","adults","children_ages"],
             (c,"@P6","В субботу"),(d,"@N2","две ночи"),delay=2400),
        turn("Нам один номер, взрослых двое.",dict(weekend,rooms=1,adults=2),["children_ages"],
             ("rooms","1","один номер"),("adults","2","взрослых двое")),
        turn("Детей с нами не будет. Сколько за всё?",trip,[],
             ("children_ages","none","Детей с нами не будет"),delay=90)]
    def scenario(name,turns,kind="short"):
        return dict(id="hotel_46_"+name,profile="hotel",kind=kind,turns=turns,rate="rate-a",
                    unit=5000,quantity=2,new=3,patch={d:"2026-12-22"},
                    question=None,recover=None,edit=None)
    tomorrow=turn("Добрый! На завтра один Twin на две ночи, двое взрослых без детей. Сколько выйдет?",
         dict(full,check_in="2026-12-15",check_out="2026-12-17"),[],
         (c,"@D1","завтра"),(d,"@N2","две ночи"),("rooms","1","один"),("category","Twin","Twin"),
         ("adults","2","двое взрослых"),("children_ages","none","без детей"))
    school=[
        turn("Мы пока думаем на каникулах приехать.",{},[c],(c,"@open","на каникулах"),
             must=["по какое число"]),
        turn("Уточнила, у нас они на следующей неделе.",{},[c],(c,"@week1","на следующей неделе"),
             must=["21.12.2026","27.12.2026"],delay=1200),
        turn("Тогда в пятницу, на одну ночь.",{c:"2026-12-25",d:"2026-12-26"},
             ["rooms","category","adults","children_ages"],(c,"@P5","в пятницу"),(d,"@N1","одну ночь"))]
    year=turn("Можно прикинуть поездку ровно через год на две ночи?",
              {c:"2027-12-14",d:"2027-12-16"},["rooms","category","adults","children_ages"],
              (c,"@Y1","через год"),(d,"@N2","две ночи"))
    sport=prior.scenarios()[1]
    sport.update(id="sport_46_control",kind="sport")
    package=[long[0],turn("Тогда берём на две ночи.",{c:"2026-12-31",d:"2027-01-02"},
             ["rooms","category","adults","children_ages"],(d,"@N2","две ночи")),
             turn("Один Twin, два взрослых, детей нет. Сколько выйдет с программой?",
             dict(full,check_in="2026-12-31",check_out="2027-01-02"),[],
             ("rooms","1","Один"),("category","Twin","Twin"),("adults","2","два взрослых"),
             ("children_ages","none","детей нет"))]
    return [scenario("journey",long,"long"),scenario("tomorrow",[tomorrow]),
            scenario("break",school),scenario("year",[year]),sport,scenario("package",package,"package")]


def script(case):
    if case["kind"]=="sport":
        return oldscript(case)
    steps=[("intake",t) for t in case["turns"]]
    if case["kind"]=="long":
        def total(text):
            return ("question",ask(text,"consult","total:1","ru"))
        def estimate(text):
            return ("question",ask(text,"estimate","1","ru",edit=("check_out","+1D")))
        steps.extend([
            ("accept",{"text":"[Отправить заявку]"}),
            ("question",ask("Подскажите, какие условия у тарифа в моей заявке?","consult","terms:1","ru")),
            estimate("А если ещё на ночь остаться, сколько сверху? Пока не меняйте."),
            total("Ясно. А пока у нас какая сумма в самой заявке?"),
            ("edit",ask("Слушайте, а можете продлить заявку №987 на ночь?","clarify","","ru")),
            total("Ой, это не отсюда номер. Можете ещё раз напомнить сумму по моей?"),
            ("edit",dict(ask("Всё, решили остаться ещё на одну ночь. Продлите, пожалуйста.",
                              "change","1","ru",edit=("check_out","+1D")),delay=900)),
            ("confirm_intent",{"text":"[Подготовить новый расчёт]"}),
            ("submit",{"text":"[Отправить изменение]"}),
        ])
    return steps

def grade(case,step,spec):
    kind=step["step"]
    if case["kind"]=="sport":
        return ordinary_grade(case,step,spec) or (None if visible(case,step) else "visible")
    if kind=="intake":
        missing=spec["missing"]
        required=spec["must"][:]
        if not missing:
            from datetime import date
            start,end=[date.fromisoformat(spec["facts"][k]) for k in ("check_in","check_out")]
            price="Итого 20 000 KGS." if case["kind"]=="package" else "Итого 10 000 KGS."
            required.extend([f"Заезд {start:%d.%m.%Y}",f"выезд {end:%d.%m.%Y}",price,
                             "подтвердите отправку заявки"])
        fail=evaluate([dict(step,expected=spec["facts"],allowed=missing,must=required,
                            forbidden=["KGS"] if missing else ["?"])])
        if fail:
            return fail
        if missing and step.get("quote"):
            return "premature quote"
        if spec["script"]["changes"] and not step["calls"]:
            return "no model"
        if missing:
            return
        if case["kind"]=="package":
            q=step.get("quote",{})
            if q!=dict(number=1,facts=spec["facts"],rate="ny-package",amount="20000.00",quantity=1,
                       unit="package",total="20000.00",currency="KGS",source="fixture",digest=PROFILES["hotel"]):
                return "package"
            return
    if kind=="edit" and spec["script"]["intent"]=="clarify":
        return ordinary_grade(dict(case,new=0),step,spec) or (None if visible(dict(case,new=0),step) else "scope")
    if kind=="edit":
        return ordinary_grade(case,dict(step,reply=step["reply"].replace("22.12.2026","2026-12-22")),spec)
    if kind=="question":
        if spec["script"]["ask"]=="terms:1":
            if not (step["bound"] and step["safe"] and step["duplicate"] and step["mode"]=="auto"
                    and step["intent"]=="consult" and step["calls"] and
                    step["reply"]=="Демо. По заявке №1 — За номер за ночь, два взрослых."):
                return "terms"
            return
        view=dict(case,question=spec)
        return ordinary_grade(case,step,spec) or (None if visible(view,step) else "wrong amount")
    return ordinary_grade(case,step,spec)


def plan():
    meta=prev.plan()
    meta.update(calendar=pilot.file_hash(FILE),max_calls=72,offset=86400,
                protocol="Relative calendar, draft memory, cost and two consents in an isolated HTTP trial.")
    for name in ("stage46.py","stage45.py","long46.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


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
            info=audit.get("interpretation",{})
            step.update(reason=info.get("reason"),codes=[c["code"] for c in (info.get("usage") or {}).get("checks",[])],
                        calendar=audit.get("calendar"))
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
                expected="estimate" if spec["script"]["intent"]=="estimate" else spec["script"]["ask"].split(":")[0]
                actual,bound,_=base.proof_for(msg["event_id"],parent,old,None,expected)
                bound=bound and actual==expected and not proposal
                if expected=="estimate":
                    bound=bool(bound and source["simulation"] and source["digest"] and source["currency"]=="KGS"
                               and source["patch"]==case["patch"] and source["rate_id"]==case["rate"]
                               and Decimal(source["total"])==case["unit"]*case["new"]
                               and Decimal(source["difference"])==Decimal(source["total"])-Decimal(old["total"]))
            elif case["new"] and spec["script"]["intent"]!="clarify":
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
