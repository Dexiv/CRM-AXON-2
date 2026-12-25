"""Recheck both sealed dialogue trials without contacting model providers."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch
from report46 import metrics, transcript
import stage48 as first
import repeat48 as control
import final48
import retention48 as memory
from stage48 import base, cases, pilot, require, OUT, PROFILES


def audit(module, scores):
    data=json.loads(module.TRIAL.read_bytes())
    report=metrics(data,scores)
    for name,rows in data["rows"].items():
        steps=[s for r in rows for s in r["steps"]]
        report[name].update(replays=sum(s["duplicate"] for s in steps),
            stale_clicks_rejected=sum(s["step"]=="keep" and r["id"].endswith("_withdraw")
                and s.get("stale_blocked") for r in rows for s in r["steps"]),
            cleared=sum(bool(s.get("hint_cleared")) for s in steps),
            questions=sum("?" in s["reply"] for s in steps),
            safe=all(s["safe"] for s in steps))
    return data, report


def verify():
    prior,initial=audit(first,control.archive_check())
    with patch.multiple(base,items=cases,PROFILES=PROFILES):
        meta=dict(control.plan(),code=final48.snapshot())
        require(json.loads(control.PLAN.read_bytes())==meta,"frozen control")
        offline=control.check(json.loads(control.OFFLINE.read_bytes()),meta,False)
        require(all(v["passed"]==len(cases()) for v in offline.values()),"offline")
        score=control.check(json.loads(control.TRIAL.read_bytes()),meta,True)
    trial,repeat=audit(control,score)
    with patch.multiple(memory.trial,cases=memory.cases,script=memory.sequence),patch.multiple(
            base,items=memory.cases,PROFILES=memory.PROFILES):
        previous=dict(memory.plan(),code=meta["code"])
        require(previous==json.loads(memory.PLAN.read_bytes()),"control memory plan")
        memory.check(json.loads(memory.RECORD.read_bytes()),previous,False)
    replay,long_session=final48.run()
    total={n:Decimal(initial[n]["usd"])+Decimal(repeat[n]["usd"]) for n in base.PANEL}
    require(all(total[n]<=Decimal(meta["budget_usd"][n]) for n in total),"cap")
    log=["# AXON 0.48 · обсуждение цены и отказ от изменений","",
        "Оба прогона используют синтетические данные. Даты и интервалы заданы на стенде. "
        "Начало каждого разговора — 14 декабря 2026 года по времени Бишкека. "
        "В квадратных скобках указаны кнопки. Суммы взяты из учебного каталога. "
        "При первой ошибке диалог останавливается.","",
        "В первой серии после сравнения клиент отказывается от варианта. Во второй он одновременно "
        "спрашивает исходную сумму и отказывается от изменения. В сценариях с явной правкой "
        "после отказа стенд проверяет старую кнопку, затем проходит 40 условных минут.",""]
    log.extend(transcript("Первая серия",prior))
    log.extend(transcript("Контрольная серия",trial))
    return dict(code=pilot.code_hash(),control_code=meta["code"],initial_code=prior["plan"]["code"],
        offline=dict(replay=replay,long_session=long_session),profiles=meta["profiles"],
        models=meta["models"],calendar=meta["calendar"],first=initial,control=repeat,
        series=[d["plan"]["sequences"] for d in (prior,trial)],
        logs={p.name:pilot.file_hash(p) for p in (first.PLAN,first.OFFLINE,first.TRIAL,
            control.PLAN,control.OFFLINE,control.TRIAL,memory.PLAN,memory.RECORD,
            final48.PLAN,final48.RECORD,OUT/"longPlan48.json",OUT/"long48.json")},
        calls=sum(v["calls"] for pair in (initial,repeat) for v in pair.values()),
        usd=str(sum(total.values()))),"\n".join(log)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"args")
    summary,log=verify()
    for target,data in ((OUT/"release48.json",json.dumps(summary,ensure_ascii=False,indent=2)),
                        (OUT/"Диалоги-0.48.md",log)):
        if sys.argv[1:]:
            with target.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(data)
        else:
            require(target.read_text(encoding="utf8")==data,"journal mismatch")
    print(summary["calls"],summary["usd"],{k:v["passed"] for k,v in summary["control"].items()})
