"""Recheck both code revisions, receipts, model ledgers and long offline sessions."""
from decimal import Decimal
from unittest.mock import patch
import json
import sys

import control47 as last
import retention47
from control47 import OUT, base, pilot, require
from report46 import metrics, transcript

MEMORY=OUT/"repeatMemory47.json"
MEMORY_PLAN=OUT/"repeatMemoryPlan47.json"


def memory(freeze=False):
    with patch.multiple(retention47,PLAN=MEMORY_PLAN,RECORD=MEMORY):
        return retention47.run(freeze)


def verify():
    old=last.history()
    with patch.multiple(base,items=last.cases,PROFILES=last.PROFILES):
        meta=last.plan()
        require(meta==json.loads(last.PLAN.read_bytes()),"control changed")
        offline=last.check(json.loads(last.OFFLINE.read_bytes()),meta,False)
        require(all(s["passed"]==len(last.cases()) for s in offline.values()),"offline")
        data=json.loads(last.TRIAL.read_bytes())
        result=last.check(data,meta,True)
    initial=json.loads(last.trial.TRIAL.read_bytes())
    for name,rows in data["rows"].items():
        for row in rows:
            prior=next(r for r in initial["rows"][name] if r["id"]==row["id"])
            require([(s["step"],s["text"],s["delay"]) for s in row["steps"]]==
                [(s["step"],s["text"],s["delay"]) for s in prior["steps"][:len(row["steps"])]],"messages changed")
    memory()
    require(json.loads(MEMORY_PLAN.read_bytes())["code"]==meta["code"],"memory revision")
    soak=json.loads(MEMORY.read_bytes())["rows"]
    total={name:str(Decimal(stats["usd"])+Decimal(old["results"][name]["usd"])) for name,stats in result.items()}
    require(all(Decimal(v)<=Decimal(meta["budget_usd"][k]) for k,v in total.items()),"total")
    control=metrics(data,result)
    for name,rows in data["rows"].items():
        for failure in control[name]["failures"]:
            last_step=next(r for r in rows if r["id"]==failure["id"])["steps"][-1]
            failure["checks"]=last_step.get("checks",[])
    logs={p.name:pilot.file_hash(p) for p in (last.PLAN,last.TRIAL,last.OFFLINE,MEMORY,MEMORY_PLAN,
        retention47.PLAN,retention47.RECORD,last.SNAPSHOT,OUT/"release47.json")}
    summary=dict(initial_code=old["code"],code=meta["code"],profiles=meta["profiles"],models=meta["models"],
        calendar=meta["calendar"],initial=old["results"],control=control,logs=logs,
        calls=old["calls"]+sum(s["calls"] for s in result.values()),cost_by_provider=total,
        usd=str(sum(map(Decimal,total.values()))),memory={name:dict(events=len(rows[0]["steps"]),
             seconds=sum(t["delay"] for t in rows[0]["steps"]),replays=sum(t["duplicate"] for t in rows[0]["steps"]))
             for name,rows in soak.items()})
    lines=["# AXON 0.47 · контроль после изменения формулировок","",
        "Оба диалога начаты заново. 14 декабря 2026 года, Бишкек. Учебные тарифы, синтетические реплики, "
        "виртуальные паузы и настоящие вызовы API. В квадратных скобках показаны действия клиента.",""]
    lines.extend(transcript("Повторная проверка",data))
    return summary,"\n".join(lines)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"],["--memory"]),"arguments")
    if sys.argv[1:]==["--memory"]:
        memory(True)
    else:
        summary,log=verify()
        for path,value in ((OUT/"summary47.json",json.dumps(summary,ensure_ascii=False,indent=2)),
                          (OUT/"Контроль-0.47.md",log)):
            if sys.argv[1:]:
                with path.open("x",encoding="utf8",newline="\n") as out:
                    out.write(value)
            else:
                require(path.read_text(encoding="utf8")==value,"journal mismatch")
        print(summary["calls"],summary["usd"],summary["control"])
