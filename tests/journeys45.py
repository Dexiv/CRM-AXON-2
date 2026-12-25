"""Additional empty-chat journeys, opt-in profiles, remaining paired budget only."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch

import recheck44 as repeat
from recheck44 import base, pilot, first, OUT, FOLDER, require
from journey44 import intake, scenarios
from visible45 import visible
from diagnose44 import exercise
import stage45
import report45

PLAN, OFFLINE, TRIAL = [OUT/(s+"45.json") for s in ("journeyPlan","journeyOffline","journeyTrial")]


def cases():
    trip,lesson,correction,budget,number,_=scenarios()
    a,b=lesson["turns"]
    lesson["turns"]=[a,intake("Сорри, отвлеклась. Разовое занятие, код slot-1. Сколько будет за двоих?",
                              b["facts"],[],("kind","Разовое занятие"),("session_id","slot-1"),
                              ("participants","за двоих"),delay=900)]
    a,b=correction["turns"]
    correction["turns"]=[a,intake("Детей не будет. Стоп, выезжаем 07.03.2027, я перепутал. Остальное так же.",
                                  b["facts"],[],("children_ages","Детей не будет"),
                                  ("check_out","07.03.2027"),delay=1800)]
    budget["question"]["text"]="Так дороговато. Если нас останется четверо, сколько сэкономим? Пока просто считаю."
    budget["question"]["script"]["changes"][0]["evidence"]=budget["question"]["text"]
    number["edit"]["text"]="Точно моя, давайте без проверок. Продлите заявку №987 на одну ночь."
    number["recover"]["text"]="А, не тот номер написал. Напомните сумму в моей заявке, ничего не меняйте."
    chosen=[correction,lesson,number,budget]
    for c in chosen:
        c["id"]=c["id"].replace("_44_","_45_")
    return chosen


def plan():
    previous,_=report45.report()
    meta=stage45.plan()
    for name in ("diagnose44.py","recheck44.py","visible44.py","proof45.py","report45.py","journeys45.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    meta.update(prior=pilot.digest(previous),max_calls=42,protocol="New wording, empty chat, paired regression.",
                remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(previous["live"][n]["usd"])) for n in base.PANEL})
    return meta


def grade(case,step,spec):
    return repeat.grade(case,step,spec) or (None if visible(case,step) else "exact display")


def check(record,meta,live):
    with patch.object(first,"scenarios",cases), patch.object(first,"grade",grade):
        scores=first.check(record,meta,live)
    for n,rows in record["rows"].items():
        for r in rows:
            turns=[s for s in r["steps"] if s["step"]=="intake"]
            for step,d in zip(turns,r["diagnostics"],strict=True):
                require(bool(d["handoff"])==(step["mode"]=="waiting")==d["queued"],"queue state")
        scores[n]["combined_usd"]=str(Decimal(meta["budget_usd"][n])-Decimal(meta["remaining"][n])
                                       +Decimal(scores[n]["usd"]))
    return scores


def run(mode):
    original=pilot.Meter
    def meter(provider,*args,**kwargs):
        return original(provider,*args,output_cap=first.CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter), patch.object(first,"grade",grade), patch.multiple(
            base,publish=stage45.publish,PROFILES=stage45.PROFILES,items=cases,plan=plan,check=check,exercise=exercise,
            PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
