"""Audit the two frozen paired series without a network, including unsuccessful dialogues."""
import json
from decimal import Decimal
from math import ceil
from statistics import median
import sys
from hashlib import sha256
from zipfile import ZipFile
from unittest.mock import patch
from repeat46 import original,base,require,OUT,pilot,PROFILES,archive_check
import repeat46


def metrics(record,scores):
    results={}
    for name,rows in record["rows"].items():
        turns=[step for row in rows for step in row["steps"]]
        times=sorted(sum(c["ms"] for c in step["calls"]) for step in turns if step["calls"])
        failures=[dict(id=row["id"],at=len(row["steps"]),error=row["error"].removeprefix("step 1: "),mode=row["steps"][-1]["mode"],
                       reason=row["steps"][-1].get("reason"),codes=row["steps"][-1].get("codes",[]))
                  for row in rows if row["error"]]
        results[name]=dict(scores[name],attempted=len(rows),failures=failures,turns=len(turns),
            handovers=sum(step["mode"]=="waiting" for step in turns),
            lengths=[len(row["steps"]) for row in rows],timed=len(times),
            median_ms=median(times),p95_ms=times[ceil(.95*len(times))-1],
            models=sorted({c["resolved_model"] for t in turns for c in t["calls"]}),
            timeouts=sum(c["status"]=="timeout" for t in turns for c in t["calls"]))
    return results


def transcript(label,data):
    lines=["## "+label,""]
    for name,rows in data["rows"].items():
        lines.extend(["### "+data["plan"]["models"][name],""])
        for row in rows:
            lines.extend(["#### "+row["id"]+" · "+("пройдено" if row["completed"] else "остановлено"),""])
            for index,step in enumerate(row["steps"],1):
                if step["delay"]:
                    lines.extend([f'*Пауза {step["delay"]/60:g} мин.*',""])
                lines.extend([f"**{index}. Клиент**  ",step["text"],"","**AXON**  ",
                              step["reply"] or "*Ответ отсутствует. Режим — "+step["mode"]+".*",""])
            if row["error"]:
                last=row["steps"][-1]
                lines.extend(["*Остановка на шаге "+str(len(row["steps"]))+" · "+row["error"].removeprefix("step 1: ")+
                              " · "+str(last.get("reason",""))+" "+", ".join(last.get("codes",[]))+"*",""])
    return lines


def verify():
    scores=archive_check()
    first=json.loads(original.TRIAL.read_bytes())
    with patch.multiple(base,items=repeat46.cases,PROFILES=PROFILES):
        plan=repeat46.plan()
        snapshot=OUT/"sources-d5b55ae11528.zip"
        require(sha256(snapshot.read_bytes()).hexdigest()=="13270f6ae1b5fdabcc9b0396d3486e12606b23014595917b309cfb62d4b49809","second snapshot")
        with ZipFile(snapshot) as archive:
            digest=sha256()
            for name in sorted(archive.namelist()):
                content=archive.read(name).replace(b"\r\n",b"\n")
                digest.update(name.encode()+b"\0"+sha256(content).digest())
            plan["code"]=digest.hexdigest()
        require(plan==json.loads(repeat46.PLAN.read_bytes()),"revision")
        offline=repeat46.check(json.loads(repeat46.OFFLINE.read_bytes()),plan,False)
        require(all(v["passed"]==len(repeat46.cases()) for v in offline.values()),"offline")
        second=json.loads(repeat46.TRIAL.read_bytes())
        repeated=repeat46.check(second,plan,True)
    total={n:str(Decimal(scores[n]["usd"])+Decimal(repeated[n]["usd"])) for n in base.PANEL}
    require(all(Decimal(total[n])<=Decimal(plan["budget_usd"][n]) for n in total),"cap")
    lines=["# AXON 0.46 · журнал испытаний","",
        "Условная дата начала диалогов — понедельник, 14 декабря 2026 года, Бишкек. Все обращения синтетические. "
        "Действия в квадратных скобках имитируют выбор клиента. Суммы из локального учебного каталога. "
        "Показаны и прерванные диалоги. Каждая серия начинается с пустых чатов.",""]
    logs={p.name:pilot.file_hash(p) for module in (original,repeat46) for p in (module.PLAN,module.OFFLINE,module.TRIAL)}
    lines.extend(transcript("Первая серия",first))
    lines.extend(transcript("Повтор после правок",second))
    return dict(code=plan["code"],initial_code=first["plan"]["code"],models=plan["models"],profiles=plan["profiles"],
                calendar=plan["calendar"],logs=logs,first=metrics(first,scores),repeat=metrics(second,repeated),
                calls=sum(r["calls"] for s in (scores,repeated) for r in s.values()),
                by_provider=total,usd=str(sum(map(Decimal,total.values())))),"\n".join(lines)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"arguments")
    result,log=verify()
    for path,value in ((OUT/"report46.json",json.dumps(result,ensure_ascii=False,indent=2)),
                       (OUT/"Диалоги-0.46.md",log)):
        if sys.argv[1:]:
            with path.open("x",encoding="utf-8",newline="\n") as out:
                out.write(value)
        else:
            require(path.read_text(encoding="utf-8")==value,"different "+path.name)
    print(result["calls"],result["usd"],result["repeat"])
