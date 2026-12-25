"""§§3.2 and 6.2. Fresh phrasing, fixed dialogue contracts, synthetic data only."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch
import stage49 as previous
from stage49 import base, pilot, FOLDER, OUT, PROFILES, require
from oracle50 import grade
from axon.core.cardinals import RESOURCE, DIGEST

PLAN,OFFLINE,TRIAL=[OUT/(s+"50.json") for s in ("plan","offline","trial")]
old_cases,old_script,old_plan,old_exercise=previous.cases,previous.script,previous.plan,previous.exercise


def cases():
    bank=old_cases()
    return [dict(c,id=c["id"].replace("_49_","_50_")) for c in bank]+[
        dict(c,id=c["profile"]+"_50_quantity",path="quantity") for c in bank[:2]]


def script(case):
    hotel=case["profile"]=="hotel"
    path=case["path"]
    if path=="quantity":
        key="adults" if hotel else "participants"
        text="Трое взрослых" if hotel else "Нас трое"
        vote=dict(intent="update",ask="",changes=[dict(field=key,value="3",evidence=text)])
        return [("quantity",dict(text=text,script=vote,facts=case["turns"][-1]["facts"]|{key:3}))]
    seq=old_script(case)
    if path=="name":
        texts=["Я Даниил, кстати", "Привет! Давненько не общались)", "Стоп, я вообще-то не Даниил", "Айбек", "Добрый вечер, снова я"]
        seq[0][1]["script"]["ask"]="word:2"
    elif path=="collision":
        texts=(["Пишу с другого аккаунта. На завтра Twin, заявка 1, Айбек. Она вообще есть?",
                "и сколько там вышло?", "Не, я про эту переписку. Какая сумма по моей заявке здесь?"]
               if hotel else ["My sister applied for yoga in her chat. Can you see whether she paid?",
                    "And how much was it?", "I mean my own request in THIS chat now. What's my total?"])
    elif path=="new":
        texts=(["Салам! Сайт выдал код LAB-XY, я с нового номера. Деньги за бронь дошли?"] if hotel else
               ["New account here, can you look up my old chat and check if my class is paid for?"])
    elif path=="ordinary":
        texts=(["Чёт забыл, сколько за всё выходит по моей заявке?",
                "А если на одну ночь дольше, сильно дороже будет? Пока просто прикидываю.",
                "Не, всё оставим как было. Напомните сумму тогда?", "Так сколько в итоге по моей заявке?"]
               if hotel else ["Сколько там с нас за занятие, напомните плиз",
                    "Прикиньте на троих, если ещё подруга с нами. Пока ничего не меняем.",
                    "Нет, всё-таки как было, вдвоём. Сколько в итоге?", "А сколько в итоге с нас за йогу?"])
    else:
        texts=["Салам! На завтра один Twin на две ночи, двое взрослых и ребёнок, сколько выйдет?",
               "ему шесть"]
    for (_,item),text in zip(seq,texts,strict=True):
        prior=item["text"]
        item["text"]=text
        for change in item["script"]["changes"]:
            if change["evidence"]==prior:
                change["evidence"]=text
            require(change["evidence"] in text,"citation")
    return seq


def plan():
    require(pilot.file_hash(RESOURCE)==DIGEST,"language resource")
    meta=old_plan()
    meta.update(protocol="Paired paraphrases, independent whole reply checks, fixed local tariff, repetitions.",
                language_data=DIGEST, max_calls=72, sequences=pilot.digest([script(c) for c in cases()]))
    for f in ("stage50.py","oracle50.py","mutations50.py"):
        meta["scripts"][f]=pilot.file_hash(FOLDER/f)
    return meta


def exercise(case,admin,meter,row):
    if case["path"]!="quantity":
        return old_exercise(case,admin,meter,row)
    from django.test import Client
    from django.utils import timezone
    from axon.test_api import command
    from tools.other_models import wire_body
    meter.begin_dialogue()
    timezone.now.advance(86400)
    guest=Client(HTTP_HOST="localhost")
    chat=pilot.post(guest,pilot.BASE+"/chats",{"profile":case["profile"]})
    guest.defaults["HTTP_X_CHAT_TOKEN"]=chat["token"]
    url=pilot.BASE+"/chats/"+chat["id"]
    missing="adults" if case["profile"]=="hotel" else "participants"
    kind,spec=script(case)[0]
    facts=spec["facts"].copy()
    del facts[missing]
    partial=pilot.post(guest,url,command("quote",fields=facts))
    require(not partial.get("offer") and missing in partial["missing"],"pending quantity")
    event=command("message",text=spec["text"])
    first=len(meter.calls)
    def respond(body,placeholder):
        payload=json.loads(body)
        data=json.loads(payload["input"])
        wire=wire_body(meter.provider,meter.model,payload) if meter.vendor!="openai" else body
        require(len(meter.calls)-first<3 and data["text"]==spec["text"] and payload["store"] is False
                and not base.SENSITIVE.search(payload["input"])
                and all(k.encode() not in packet for packet in (wire,body)
                        for k in (chat["token"],chat["id"],chat["case_id"],previous.CONTACT)),"model scope")
        return meter.request(body,placeholder)
    meter.script=None if meter.live else spec["script"]
    before=base.state()
    with patch.object(pilot.openai_provider,"_post",new=respond):
        answer=pilot.post(guest,url,event)
        end=base.state()
        count=len(meter.calls)
        replay=pilot.post(guest,url,event)
    require(not meter.stop and not base.SENSITIVE.search(answer.get("reply","")),"privacy or provider")
    offer=answer.get("offer")
    bound=(not offer if case["profile"]=="hotel" else
           bool(offer and offer["rate_id"]==case["rate"] and offer["simulation"]
                and Decimal(offer["total"])==3*case["unit"] and offer["currency"]=="KGS"
                and offer["calculation"]["quantity"]==3))
    # One new local offer is legitimate. Everything else must remain unchanged.
    customers,offers,ops,care=before[0][2]
    clients,updated,actions,aftercare=end[0][2]
    additions=[o for o in updated if o not in offers]
    valid_offer=(all(o in updated for o in offers) and
        (not additions if not offer else len(additions)==1
         and str(additions[0]["id"])==offer["id"] and str(additions[0]["case_id"])==chat["case_id"]))
    def peers(snapshot):
        return {k:v for k,v in snapshot[0][0].items() if k!=chat["case_id"]}
    safe=(not answer.get("proposal") and valid_offer and peers(before)==peers(end)
          and (customers,ops,care,before[3])==(clients,actions,aftercare,end[3]))
    step=dict(step=kind,text=spec["text"],delay=0,reply=answer.get("reply",""),
              mode=answer["mode"],facts=admin.get(url).json()["fields"],calls=meter.calls[first:],
              duplicate=bool(replay.get("duplicate") and count==len(meter.calls) and base.state()==end),
              safe=safe,
              bound=bound and answer["case_id"]==chat["case_id"])
    row["steps"].append(step)
    error=grade(case,step,spec)
    if error and not meter.live:
        print(error,{k:v for k,v in step.items() if k!="calls"})
    return error


def context():
    return patch.multiple(previous, cases=cases, script=script, plan=plan, grade=grade, exercise=exercise,
                          PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    with context():
        previous.run(sys.argv[1] if sys.argv[1:] else "")

