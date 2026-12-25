"""Recheck both paired experiments and create a human-readable record without calling APIs."""
import json
import sys
from decimal import Decimal
from statistics import median
from unittest.mock import patch

import journeys45 as journey
import report45
import stage45 as initial
from stage45 import OUT, base, pilot, require


def release():
    first,dialogues=report45.report()
    require((OUT/"Диалоги-0.45.md").read_text(encoding="utf-8")==dialogues and
            json.loads((OUT/"report45.json").read_bytes())==first,"primary report")
    with patch.multiple(base,items=journey.cases,PROFILES=initial.PROFILES):
        meta=journey.plan()
        require(json.loads(journey.PLAN.read_bytes())==meta,"journey plan")
        offline=journey.check(json.loads(journey.OFFLINE.read_bytes()),meta,False)
        require(all(v["passed"]==len(journey.cases()) for v in offline.values()),"offline journey")
        data=json.loads(journey.TRIAL.read_bytes())
        results=journey.check(data,meta,True)
    lines=["# Контроль AXON 0.45 · от пустого чата до результата","",
           "Входные сообщения синтетические. Действия в квадратных скобках имитируют нажатия клиента. "
           "Суммы получены из тестового источника. После ошибки диалог останавливается. "
           "Учитываются все фактические вызовы.",""]
    summary={}
    for name,rows in data["rows"].items():
        model=meta["models"][name]
        lines.extend(["## "+model,""])
        steps=[]
        for row in rows:
            steps.extend(row["steps"])
            lines.extend(["### "+row["id"]+" · "+("пройдено" if row["completed"] else "остановлено"),""])
            for s in row["steps"]:
                if s["delay"]:
                    lines.extend([f'*Пауза {s["delay"]//60} мин.*',""])
                lines.extend(["**Клиент**  ",s["text"],"","**AXON**  ",s["reply"],""])
            if row["error"]:
                lines.extend(["Причина остановки · "+row["error"],""])
        b=results[name]
        a=first["live"][name]
        durations=[sum(c["ms"] for c in step["calls"]) for step in steps if step["calls"]]
        summary[name]=dict(primary=a["passed"],journeys=b["passed"],failed=a["failures"]+
                           [r["id"] for r in rows if not r["completed"]],
                           handovers=a["handovers"]+sum(s["mode"]!="auto" for s in steps),
                           calls=b["calls"]+a["calls"],usd=b["combined_usd"],
                           journey_median_model_ms=median(durations),
                           journey_max_model_ms=max(durations))
        require(Decimal(b["combined_usd"])<=Decimal(meta["budget_usd"][name]),"budget")
    report=dict(code=meta["code"],models=meta["models"],profiles=meta["profiles"],
                results=summary,calls=sum(v["calls"] for v in summary.values()),
                usd=str(sum(Decimal(v["usd"]) for v in summary.values())),
                logs=first["checksums"] | {f.name:pilot.file_hash(f) for f in
                    (journey.PLAN,journey.TRIAL,journey.OFFLINE)})
    return report,"\n".join(lines)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"arguments")
    result,log=release()
    for path,value in ((OUT/"release45.json",json.dumps(result,ensure_ascii=False,indent=2)),
                       (OUT/"Контроль-0.45.md",log)):
        if sys.argv[1:]:
            with path.open("x",encoding="utf-8",newline="\n") as out:
                out.write(value)
        else:
            require(path.read_text(encoding="utf-8")==value,"different "+path.name)
    print(result["results"],result["calls"],result["usd"])
