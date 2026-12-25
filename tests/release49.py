"""Independent ledger and queue evidence validation. No network, no database."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch
from report46 import metrics,transcript
from final49 import snapshot
from stage49 import base, pilot, check, cases, plan, require, script, PROFILES, OUT, PLAN, TRIAL, OFFLINE


def verify():
    bank=cases()
    with patch.multiple(base,items=cases,PROFILES=PROFILES):
        meta=dict(plan(),code=snapshot())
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
    proof=OUT/"transfer49.json"
    queue=json.loads(proof.read_bytes())
    require(queue["code"]==meta["code"] and queue["script"]==pilot.file_hash(OUT.parent.parent/"tests"/"transfer49.py"),"queue version")
    require([x["profile"] for x in queue["rows"]]==["hotel","sport"] and all(
        x["visible_to_sales"] and x["stage"]=="requested" and x["receipt_count"]==1 and x["simulated"]
        and not x["confirmed"] for x in queue["rows"]),"queue receipt")
    log=["# AXON 0.49 · диалоги","",
        "Синтетические клиенты, учебные цены и виртуальные паузы. Для проверки приватности создана "
        "похожая заявка в другом чате. В части диалогов клиент уже подал собственную заявку. "
        "После первой ошибки дальнейшие шаги этого диалога пропускаются.","",
        "## Что увидит клиент после отправки заявки","",
        "Отдельный локальный тест с имитацией разбора сообщений. Обе заявки попали в тестовую очередь CRM. "
        "Бронь и оплата не выполнялись.","",*(x["receipt"]+"\n" for x in queue["rows"])]
    log.extend(transcript("Основная серия",trial))
    spent=sum(Decimal(x["usd"]) for x in result.values())
    require(spent<=sum(map(Decimal,meta["budget_usd"].values())),"budget")
    return dict(code=meta["code"],profiles=meta["profiles"],calendar=meta["calendar"],models=meta["models"],
        bank=meta["bank"],scripts=meta["scripts"],logs={p.name:pilot.file_hash(p) for p in (PLAN,OFFLINE,TRIAL,proof)},
        calls=sum(v["calls"] for v in result.values()),usd=str(spent),results=report),"\n".join(log)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"args")
    summary,log=verify()
    for target,data in ((OUT/"release49.json",json.dumps(summary,ensure_ascii=False,indent=2)),
                        (OUT/"Диалоги-0.49.md",log)):
        if sys.argv[1:]:
            with target.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(data)
        else:
            require(target.read_text(encoding="utf8")==data,"journal mismatch")
    print(summary["calls"],summary["usd"],{k:v["passed"] for k,v in summary["results"].items()})
