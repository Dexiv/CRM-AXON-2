"""Recompute ledger, dialogue outcomes and corruption test from sealed local records."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch

import final50
import mutations50
import oracle50
import repeat50 as control
import stage49 as previous
import stage50 as first
from report46 import metrics, transcript
from stage50 import base, pilot, OUT, PROFILES, require


def corruption_check():
    original=mutations50.verify()
    data=json.loads(previous.TRIAL.read_bytes())
    score={}
    for name,rows in data["rows"].items():
        accepted=total=missed=state_tests=0
        for case,row in zip(previous.cases(),rows,strict=True):
            for step,(_,spec) in zip(row["steps"],previous.script(case),strict=True):
                require(oracle50.grade(case,step,spec) is None,"false rejection")
                accepted+=1
                for s in mutations50.mutations(step["reply"]).values():
                    total+=1
                    missed+=int(oracle50.grade(case,dict(step,reply=s),spec) is None)
                for attr in ("bound","duplicate","safe"):
                    require(oracle50.grade(case,dict(step,**{attr:False}),spec),"state missed")
                    state_tests+=1
        basis=original["results"][name]
        require(total==basis["tested"] and accepted==basis["replies"] and not missed,"mutation failure")
        score[name]=dict(accepted=accepted,mutations=total,missed=missed,state_tests=state_tests)
    a,b=data["rows"].values()
    identical=sum(x["reply"]==y["reply"] for r,q in zip(a,b,strict=True)
                  for x,y in zip(r["steps"],q["steps"],strict=True))
    return dict(legacy=original,strict=score,identical_replies=identical)


def audit(initial):
    with patch.multiple(base,items=first.cases,PROFILES=PROFILES),first.context():
        meta=first.plan()
        if initial:
            meta["code"]=final50.snapshot()
        require(json.loads(first.PLAN.read_bytes())==meta,"frozen version")
        record=json.loads(first.TRIAL.read_bytes())
        dummy=previous.check(json.loads(first.OFFLINE.read_bytes()),meta,False)
        require(all(r["passed"]==len(first.cases()) for r in dummy.values()),"offline")
        result=previous.check(record,meta,True)
        scored=metrics(record,result)
        for name,rows in record["rows"].items():
            scored[name]["case_results"]={r["id"]:r["completed"] for r in rows}
            # Negative controls for every accepted original in these two new series.
            changed=0
            for c,row in zip(first.cases(),rows,strict=True):
                for step,(_,spec) in zip(row["steps"],first.script(c)):
                    if not oracle50.grade(c,step,spec):
                        for s in mutations50.mutations(step["reply"]).values():
                            require(oracle50.grade(c,dict(step,reply=s),spec),"undetected reply mutation")
                            changed+=1
            scored[name]["detected_mutations_on_accepted_turns"]=changed
        return record,scored


def verify():
    code=final50.verify()
    corruption=corruption_check()
    original,a=audit(True)
    with control.context():
        repeat,b=audit(False)
    require(code==repeat["plan"]["code"],"final model run")
    costs={k:Decimal(a[k]["usd"])+Decimal(b[k]["usd"]) for k in a}
    spent=sum(costs.values())
    require(spent<=Decimal("0.10"),"budget")
    raw=(first.PLAN, first.OFFLINE, first.TRIAL, final50.PLAN, final50.RECORD,
         control.PLAN, control.OFFLINE, control.TRIAL)
    meta=repeat["plan"]
    log=["# AXON 0.50 · проверка смысла и границ чата","",
         "Синтетические обращения, демонстрационные тарифы и условные паузы. До начала некоторых диалогов "
         "в тестовом чате уже создана заявка. В двух проверках количества остальные данные заполнены заранее. "
         "Запись останавливается при первом нарушении. Отсутствие ответа означает пустое поле ответа ассистента, "
         "даже если интерфейс показывает системное уведомление об очереди.","",
         "Серии различаются по коду и составу. Контрольный набор содержит повторные и новые реплики. "
         "Результаты первой серии сохранены. Подключения к гостинице и платежей нет.",""]
    log+=transcript("Основная серия · 11 диалогов",original)
    log+=transcript("Контрольная серия · 8 диалогов",repeat)
    return dict(code=code,initial_code=original["plan"]["code"],models=meta["models"],profiles=meta["profiles"],
                language_data=meta["language_data"],calendar=meta["calendar"],initial=a,control=b,
                calls=sum(v["calls"] for t in (a,b) for v in t.values()),usd=str(spent),
                by_provider={k:str(v) for k,v in costs.items()},corruption=corruption,
                logs={p.name:pilot.file_hash(p) for p in raw}),"\n".join(log)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"arguments")
    report,log=verify()
    for target,payload in ((OUT/"release50.json",json.dumps(report,ensure_ascii=False,indent=2)),
                           (OUT/"Диалоги-0.50.md",log)):
        if sys.argv[1:]:
            with target.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(payload)
        require(target.read_text("utf8")==payload,"journal mismatch")
    print(report["calls"],report["usd"],[(n,s["passed"]) for k in ("initial","control")
                                        for n,s in report[k].items()])
