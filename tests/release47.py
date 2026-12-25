"""Independent ledger and regression comparison. No network, no database."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch
from report46 import metrics,transcript
from stage47 import base, pilot, check, cases, plan, require, script, PROFILES, OUT, PLAN, TRIAL, OFFLINE


def baseline(bank):
    for case,prior in zip(bank[:2],("repeatOffline46","finalOffline46"),strict=True):
        rows=json.loads((OUT/(prior+".json")).read_bytes())["rows"]
        for name in base.PANEL:
            original=next(r for r in rows[name] if r["id"]==case["id"])
            require(original["completed"] and
              [(t["step"],t["text"],t["delay"]) for t in original["steps"]]==[
                (k,s["text"],s.get("delay",0)) for k,s in script(case)],"control changed")


def verify():
    bank=cases()
    baseline(bank)
    with patch.multiple(base,items=cases,PROFILES=PROFILES):
        meta=plan()
        require(json.loads(PLAN.read_bytes())==meta,"frozen version")
        offline=json.loads(OFFLINE.read_bytes())
        trial=json.loads(TRIAL.read_bytes())
        dummy=check(offline,meta,False)
        require(all(score["passed"]==len(bank) for score in dummy.values()),"offline mismatch")
        result=check(trial,meta,True)
    report=metrics(trial,result)
    for model,rows in trial["rows"].items():
        for r in rows:
            if r["error"]:
                failure=next(f for f in report[model]["failures"] if f["id"]==r["id"])
                failure["checks"]=r["steps"][-1].get("checks",[])
        report[model]["cases"]={r["id"]:dict(completed=r["completed"],events=len(r["steps"]),
            messages=sum(t["step"] not in ("accept","confirm_intent","submit") for t in r["steps"]),
            replays=sum(bool(t["duplicate"]) for t in r["steps"]),
            safe=all(t["safe"] for t in r["steps"])) for r in rows}
    log=["# AXON 0.47 · диалоги","",
        "Синтетические обращения. Начало — 14 декабря 2026 года в Бишкеке. Время на стенде изменяется программно. "
        "В квадратных скобках указаны нажатия кнопок. Цены взяты из демонстрационного каталога. "
        "Каждый диалог начинается с чистого чата. После первой ошибки дальнейшие шаги этого диалога пропускаются.",""]
    log.extend(transcript("Основная серия",trial))
    spent=sum(Decimal(x["usd"]) for x in result.values())
    require(spent<=sum(map(Decimal,meta["budget_usd"].values())),"budget")
    return dict(code=meta["code"],profiles=meta["profiles"],calendar=meta["calendar"],models=meta["models"],
        bank=meta["bank"],scripts=meta["scripts"],logs={p.name:pilot.file_hash(p) for p in (PLAN,OFFLINE,TRIAL)},
        calls=sum(v["calls"] for v in result.values()),usd=str(spent),results=report),"\n".join(log)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"args")
    summary,log=verify()
    for target,data in ((OUT/"release47.json",json.dumps(summary,ensure_ascii=False,indent=2)),
                        (OUT/"Диалоги-0.47.md",log)):
        if sys.argv[1:]:
            with target.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(data)
        else:
            require(target.read_text(encoding="utf8")==data,"journal mismatch")
    print(summary["calls"],summary["usd"],{k:v["passed"] for k,v in summary["results"].items()})
