"""Verify all versions of the trials and rebuild their totals without a key or network."""
from decimal import Decimal
import json
import sys
from unittest.mock import patch

import memory46
import report46
import final46
from final46 import OUT,PROFILES,base,pilot,require


def evidence():
    old,notes=report46.verify()
    require(old==json.loads((OUT/"report46.json").read_bytes()) and
            notes==(OUT/"Диалоги-0.46.md").read_text(encoding="utf8"),"initial report")
    with patch.multiple(base,items=memory46.cases,PROFILES=PROFILES):
        memory=memory46.plan()
        require(memory==json.loads((OUT/"memoryPlan46.json").read_bytes()),"soak revision")
        soak=memory46.grade(json.loads(memory46.RECORD.read_bytes()),memory,False)
    with patch.multiple(base,items=final46.cases,PROFILES=PROFILES):
        meta=final46.plan()
        require(meta==json.loads(final46.PLAN.read_bytes()),"final revision")
        offline=final46.check(json.loads(final46.OFFLINE.read_bytes()),meta,False)
        require(all(s["passed"]==len(final46.cases()) for s in offline.values()),"offline")
        live=json.loads(final46.TRIAL.read_bytes())
        result=final46.check(live,meta,True)
    total={n:str(Decimal(old["by_provider"][n])+Decimal(result[n]["usd"])) for n in base.PANEL}
    require(all(Decimal(total[n])<=Decimal(meta["budget_usd"][n]) for n in total),"budget")
    rows={p.name:pilot.file_hash(p) for p in (final46.PLAN,final46.OFFLINE,final46.TRIAL,
          OUT/"memoryPlan46.json",memory46.RECORD,OUT/"report46.json")}
    output=dict(old,second_code=old["code"],code=meta["code"],by_provider=total,
        calls=old["calls"]+sum(s["calls"] for s in result.values()),usd=str(sum(map(Decimal,total.values()))),
        final=report46.metrics(live,result),offline_soak=soak,logs=old["logs"]|rows)
    log=["# AXON 0.46 · контроль памяти","",
         "Дата отсчёта — 14 декабря 2026 года, Бишкек. Учебные данные и искусственные паузы. "
         "В двух чатах после разных выходных дословно повторяется одна реплика. "
         "Проверка после подачи начинается с новой заявки на завтра. "
         "Она не продолжает остановленные прогоны. Квадратные скобки обозначают нажатия кнопок.",""]
    log.extend(report46.transcript("Заключительная серия",live))
    return output,"\n".join(log)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"arguments")
    summary,log=evidence()
    for path,value in ((OUT/"release46.json",json.dumps(summary,ensure_ascii=False,indent=2)),
                       (OUT/"Контроль-0.46.md",log)):
        if sys.argv[1:]:
            with path.open("x",encoding="utf-8",newline="\n") as out:
                out.write(value)
        else:
            require(path.read_text(encoding="utf-8")==value,"different "+path.name)
    print(summary["calls"],summary["usd"],summary["final"])
