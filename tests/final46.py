"""Paired contrast on a shared follow-up, plus a separate post-submission path."""
import sys
import json
from decimal import Decimal
from unittest.mock import patch

import report46
import repeat46
from repeat46 import original, base, pilot, require, OUT, FOLDER, PROFILES, publish, CAPS

PLAN,OFFLINE,TRIAL=[OUT/(s+"46.json") for s in ("finalPlan","finalOffline","final")]
initial_script=original.script
initial_grade=original.grade


def cases():
    long,now,_,_,_,package=original_cases()
    tail=dict(now,id="hotel_46_after",kind="tail",patch=dict(check_out="2026-12-18"))
    turn=original.ask("Напомните, пожалуйста, сколько по моей заявке?","consult","total:1","ru")
    tail["follow"]=[("question",dict(turn,delay=2700))]+initial_script(long)[7:]
    pair=[]
    for index,(label,day) in enumerate((("этих",19),("следующих",26))):
        first,second=long["turns"][1:3]
        period=f"на {label} выходных"
        start=dict(first,text=f"Есть Twin {period}?",delay=0,
                   must=[f"{n}.12.2026" for n in (day,day+1)],
                   script=dict(intent="update",ask="",changes=[
                       dict(field="category",value="Twin",evidence="Twin"),
                       dict(field="check_in",value=f"@weekend{index}",evidence=period)]))
        end=dict(second,facts=dict(category="Twin",check_in=f"2026-12-{day}",check_out=f"2026-12-{day+2}"))
        pair.append(dict(long,id=f"hotel_46_window{index}",kind="contrast",turns=[start,end]))
    package["turns"][0]["missing"]=["check_out"]
    return [tail,*pair,package]


original_cases=original.cases


def script(case):
    steps=initial_script(case)
    if case["kind"]=="tail":
        steps.extend([("accept",{"text":"[Отправить заявку]"}),*case["follow"]])
    return steps


def grade(case,step,spec):
    if case["kind"]=="tail" and step["step"]=="edit" and spec["script"]["intent"]=="change":
        return original.ordinary_grade(case,dict(step,reply=step["reply"].replace("18.12.2026","2026-12-18")),spec)
    return initial_grade(case,step,spec)


def plan():
    history,_=report46.verify()
    require(history==json.loads((OUT/"report46.json").read_bytes()),"history")
    meta=original.plan()
    meta.update(prior=pilot.file_hash(OUT/"report46.json"),max_calls=39,
        remaining={n:str(Decimal(meta["budget_usd"][n])-Decimal(history["by_provider"][n])) for n in base.PANEL},
        protocol="Two different prior weekends. Identical Saturday after 40 minutes. Separate aftercare. Package control.")
    for name in ("repeat46.py","report46.py","final46.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


def check(record,meta,live):
    with patch.multiple(original,cases=cases,script=script,grade=grade):
        return original.check(record,meta,live)


def exercise(*args):
    with patch.multiple(original,script=script,grade=grade):
        return original.exercise(*args)


def run(mode):
    factory=pilot.Meter
    def meter(provider,*args,**kwargs):
        return factory(provider,*args,output_cap=CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter),patch.multiple(base,items=cases,PROFILES=PROFILES,publish=publish,plan=plan,check=check,
            exercise=exercise,PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
