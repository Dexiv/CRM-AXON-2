"""Replay the frozen paired trial, including independent checks of displayed and stored data."""
from decimal import Decimal
import json
from statistics import median
import sys
from unittest.mock import patch

import stage45 as trial
from stage45 import base, pilot, require, OUT, scenarios
from proof45 import valid


def report():
    with patch.multiple(base, items=scenarios, PROFILES=trial.PROFILES):
        meta=trial.plan()
    require(meta==json.loads(trial.PLAN.read_bytes()),"plan mismatch")
    results=[]
    for path,live in ((trial.OFFLINE,False),(trial.TRIAL,True)):
        record=json.loads(path.read_bytes())
        result=trial.check(record,meta,live)
        for name,rows in record["rows"].items():
            for case,row in zip(scenarios(),rows,strict=True):
                for index,step in enumerate(row["steps"]):
                    if row["completed"] or index<len(row["steps"])-1:
                        require(valid(case,case["turns"][index],step),"proof: "+row["id"])
            steps=[s for row in rows for s in row["steps"]]
            times=[sum(c["ms"] for c in s["calls"]) for s in steps]
            result[name].update(steps=len(steps),handovers=sum(s["mode"]!="auto" for s in steps),
                failures=[row["id"] for row in rows if not row["completed"]],
                median_model_ms=median(times),max_model_ms=max(times))
        results.append(result)
    summary=dict(code=meta["code"],profiles=meta["profiles"],models=meta["models"],
                 offline=results[0],live=results[1],calls=sum(v["calls"] for v in results[1].values()),
                 usd=str(sum(Decimal(v["usd"]) for v in results[1].values())),
                 checksums={f.name:pilot.file_hash(f) for f in (trial.PLAN,trial.TRIAL,trial.OFFLINE)})
    lines=["# AXON 0.45 · диалоги с реальными моделями","",
        "Обе модели получают одни и те же синтетические сообщения. Первая заявка создана через тестовые команды. "
        "Записи в системе и действия клиента отделены от реплик. Текст ответов собирает сервер по результатам разбора.",""]
    for name,rows in record["rows"].items():
        lines.extend(["## "+meta["models"][name],""])
        for row in rows:
            lines.extend(["### "+row["id"]+" · "+("пройдено" if row["completed"] else "требует разбора"),""])
            if row.get("applied"):
                lines.extend(["*Отдельный чат через двое суток по часам приложения. Подтверждено предпочтение «"+
                              next(iter(row["applied"]["fields"].values()))+"».*","",
                              "**AXON**  ",row["applied"]["reply"],"","*Пауза 15 минут.*",""])
            for i,step in enumerate(row["steps"]):
                if i==1 and row["id"].endswith("_status"):
                    lines.extend(["*Сотрудник подтвердил заявку и отдельно отметил начало обслуживания.*",""])
                lines.extend(["**Клиент**  ",step["text"],"","**AXON**  ",step["reply"],""])
                if step.get("receipt"):
                    lines.extend(["*После отдельного согласия новая заявка поступила на рассмотрение.*",""])
            if row["error"]:
                lines.extend(["Проверка остановлена · "+row["error"],""])
    return summary,"\n".join(lines)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"arguments")
    data,text=report()
    for path,value in ((OUT/"report45.json",json.dumps(data,ensure_ascii=False,indent=2)),
                       (OUT/"Диалоги-0.45.md",text)):
        if sys.argv[1:]:
            with path.open("x",encoding="utf-8",newline="\n") as out:
                out.write(value)
        else:
            require(path.read_text(encoding="utf-8")==value,"different "+path.name)
    print(data["live"],data["calls"],data["usd"])
