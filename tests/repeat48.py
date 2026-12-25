"""Second paired trial. Replay earlier measurements from their own source snapshot."""
import sys
import json
from decimal import Decimal
from unittest.mock import patch
from zipfile import ZipFile
from hashlib import sha256

import stage48 as original
from stage48 import base,pilot,require,OUT,FOLDER,PROFILES,publish,CAPS

PLAN,OFFLINE,TRIAL=[OUT/(s+"48.json") for s in ("repeatPlan","repeatOffline","repeat")]
ARCHIVE=OUT/"sources-355e8122fdac.zip"


def archive_check():
    require(sha256(ARCHIVE.read_bytes()).hexdigest()=="138e5ddfc5f9462fa01b210cd2c44d276971afec7f0f471f9d7fc233ac59425a","snapshot")
    old=json.loads(original.PLAN.read_bytes())
    with ZipFile(ARCHIVE) as z:
        digest=sha256()
        for name in sorted(z.namelist()):
            content=z.read(name).replace(b"\r\n",b"\n")
            digest.update(name.encode()+b"\0"+sha256(content).digest())
        require(digest.hexdigest()==old["code"],"prior hash")
    from axon.core.price_dialogue import REPLIES
    with patch.multiple(base,items=original.cases,PROFILES=PROFILES), patch.dict(REPLIES,OLD):
        require(dict(original.plan(),code=old["code"])==old,"prior scripts, bank and profiles")
        original.check(json.loads(original.OFFLINE.read_bytes()),old,False)
        data=json.loads(original.TRIAL.read_bytes())
        scores=original.check(data,old,True)
        for rows in data["rows"].values():
            for case,row in zip(original.cases(),rows,strict=True):
                for step in row["steps"]:
                    require(not display_error(case,step,OLD),"previous visible reply")
        return scores


OLD=dict(discount=dict(ru="Самостоятельно снизить цену я не могу. Если хотите, можем сравнить варианты.",
                       en="I can’t set a lower price myself. We can compare other options if you’d like."),
         budget=dict(ru="Понимаю, хочется уложиться в бюджет. Что для вас важно сохранить, если рассмотреть другой вариант?"))
NEW=dict(discount=dict(ru="Дать скидку от себя я не могу. Если готовы что-то изменить, скажите, что именно, и я проверю стоимость.",
                       en="I can’t apply a discount myself. If you’re open to changes, tell me what you’d like to adjust and I’ll check the price."),
         budget=dict(ru="Понимаю. Что в этом варианте вы готовы поменять, чтобы уложиться в бюджет?"))
cases=original.cases
initial=original.script
basic_grade=original.grade


def script(case):
    from questions41 import ask
    steps=initial(case)
    if case["path"]=="compare":
        if case["profile"]=="sport":
            steps[2][1]["text"]="Дороговато… Can we get a discount? Please reply in English."
            decline="No, we’ll stay with two. What’s our original total again?"
            lang="en"
        else:
            decline="Не будем продлевать, оставим как было. А в самой заявке в итоге сколько?"
            lang="ru"
        steps[-2]=("total",dict(ask(decline,"consult","keep_total:1",lang),delay=15))
        steps[-1]=("total",dict(steps[-1][1],delay=22))
    return steps


def plan():
    history=archive_check()
    meta=original.plan()
    meta.update(prior=pilot.file_hash(original.TRIAL),max_calls=72,
        sequences=pilot.digest([script(c) for c in cases()]),
        remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(history[n]["usd"])) for n in base.PANEL},
        protocol="Decline plus original total, within TTL. Same withdrawn edits. Check visible text separately.")
    meta["scripts"]["repeat48.py"]=pilot.file_hash(FOLDER/"repeat48.py")
    return meta


def display_error(case,step,copy):
    kind,text=step["step"],step["reply"]
    hotel=case["profile"]=="hotel"
    if any(call["status"]!="ok" for call in step["calls"]):
        return "transport"
    if kind=="intake" or kind=="keep":
        return
    if kind=="accept":
        if step["saved"]!=dict(number=1,stage="requested",operation="request",state="succeeded",
                                receipt=True,consent=True,history=[]):
            return "missing receipt"
        noun="бронирования" if hotel else "записи"
        choices=[f"Заявка №1 передана на рассмотрение. Подтверждения {noun} пока нет."]
    elif kind=="change":
        label="Выезд — 18.12.2026" if hotel else "Число участников — 3"
        choices=[label+". Пересчитать стоимость по заявке №1?"]
    elif kind=="total":
        amount="10 000" if hotel else "1 000"
        choices={"ru":[f"Демо. Заявка №1 — {amount} KGS."],
                 "ky":["Демо. №1 өтүнмө — 10 000 KGS.","Демо. №1 өтүнмөңүздүн жалпы суммасы — 10 000 KGS."],
                 "en":["Demo. Request #1 — 1,000 KGS.","Demo. Request #1 came to 1,000 KGS."]}[step["language"]]
    elif kind=="draft":
        choices=[copy["discount"]["ru" if hotel else "en"]]
    elif kind=="objection":
        choices=[copy["budget" if hotel else "discount"]["ru"]]
    elif hotel:
        choices=["Демо. "+s+" В этом варианте выезд — 18.12.2026." for s in (
             "Предварительно выходит 15 000 KGS. Это на 5 000 KGS больше, чем в заявке №1.",
             "Предварительно — 15 000 KGS (+5 000 KGS к №1).")]
    else:
        choices=["Demo. "+s+" Participants — 3." for s in (
             "The estimated total is 1,500 KGS. That’s 500 KGS more than in request #1.",
             "Estimate — 1,500 KGS (+500 KGS vs. #1).")]
    if text not in choices:
        return "visible reply"


def grade(case,step,spec):
    return basic_grade(case,step,spec) or display_error(case,step,NEW) or (
        "retained rejected estimate" if spec.get("delay")==22 and not step.get("hint_cleared") else None)


def check(record,meta,live):
    with patch.multiple(original,script=script,grade=grade):
        return original.check(record,meta,live)


def exercise(case,admin,meter,row):
    request=meter.request
    observed=[]
    def observe(body,placeholder):
        data=json.loads(json.loads(body)["input"])
        if data["text"]==script(case)[-1][1]["text"]:
            observed.append("recent_preview" not in data)
        return request(body,placeholder)
    def score(case,step,spec):
        if spec.get("delay")==22:
            step["hint_cleared"]=bool(observed and all(observed))
        if step["step"]!="keep":
            step.pop("stale_blocked",None)
        return grade(case,step,spec)
    with patch.object(meter,"request",observe),patch.multiple(original,script=script,grade=score):
        return original.exercise(case,admin,meter,row)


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
