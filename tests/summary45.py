"""Offline verification. Each protocol is checked on the source revision that produced it."""
from decimal import Decimal
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from confirm45 import ARCHIVE, FOLDER, OUT, PLAN, TRIAL, OFFLINE, base, cases, check, plan, history, require, stage45


def verify_initial():
    earlier=history()
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        with ZipFile(ARCHIVE) as archive:
            archive.extractall(root)
        target=root/"outputs"/"pilot"
        target.mkdir(parents=True)
        for filename in ("report45.json","release45.json","Диалоги-0.45.md","Контроль-0.45.md",
                         "audit45.json","Повтор-0.45.md","sources-8e63fe3b488a.zip",
                         "final45.json","finalPlan45.json","finalOffline45.json",
                         *json.loads((OUT/"release45.json").read_bytes())["logs"]):
            shutil.copyfile(OUT/filename,target/filename)
        for d in ("tests","axon","architecture"):
            directory=FOLDER.parent/d
            for f in directory.rglob("*"):
                if f.is_file() and (f.suffix==".json" or (d=="tests" and f.suffix==".py")):
                    dest=root/f.relative_to(FOLDER.parent)
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(f,dest)
        subprocess.run([sys.executable,"-X","utf8","-B","tests/audit45.py"],cwd=root,check=True)
    return earlier


def audit():
    old=verify_initial()
    with patch.multiple(base,items=cases,PROFILES=stage45.PROFILES):
        meta=plan()
        require(meta==json.loads(PLAN.read_bytes()),"code mismatch")
        offline=check(json.loads(OFFLINE.read_bytes()),meta,False)
        require(all(r["passed"]==len(cases()) for r in offline.values()),"offline")
        data=json.loads(TRIAL.read_bytes())
        results=check(data,meta,True)
    lines=["# AXON 0.45 · повторная проверка после паузы в 15 минут","",
           "Одинаковые задания для двух моделей. Сценарий с разовым занятием повторён на прежней формулировке "
           "и с новой репликой. Результаты предыдущих серий сохранены отдельно.",""]
    for n,rows in data["rows"].items():
        lines.extend(["## "+meta["models"][n],""])
        reviewed=[]
        for r in rows:
            lines.extend(["### "+r["id"]+" · "+("пройдено" if r["completed"] else "остановлено"),""])
            for s in r["steps"]:
                if s["delay"]:
                    lines.extend([f'*Пауза {s["delay"]//60} мин.*',""])
                lines.extend(["**Клиент**  ",s["text"],"","**AXON**  ",
                              s["reply"] or "*Ответ отсутствует. Текущий режим — "+s["mode"]+".*",""])
            if r["error"]:
                lines.extend(["Ошибка · "+r["error"],""])
            if any("known_repeat" in d["codes"] for d in r["diagnostics"]):
                reviewed.append(r["id"])
        results[n].update(known_repeat=reviewed,failed=[r["id"] for r in rows if not r["completed"]],
                          handovers=sum(s["mode"]!="auto" for r in rows for s in r["steps"]))
        require(Decimal(results[n]["combined_usd"])<=Decimal(meta["budget_usd"][n]),"cost limit")
    return dict(code=meta["code"],prior_code=old["code"],initial_code=old["prior_code"],models=meta["models"],profiles=meta["profiles"],
                policy=meta["policy"],before=old["before"],repeat=old["after"],after=results,
                calls=old["calls"]+sum(v["calls"] for v in results.values()),
                usd=str(sum(Decimal(v["combined_usd"]) for v in results.values()))),"\n".join(lines)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"arguments")
    result,log=audit()
    for path,value in ((OUT/"summary45.json",json.dumps(result,ensure_ascii=False,indent=2)),
                       (OUT/"Пауза-0.45.md",log)):
        if sys.argv[1:]:
            with path.open("x",encoding="utf-8",newline="\n") as out:
                out.write(value)
        else:
            require(path.read_text(encoding="utf-8")==value,"different "+path.name)
    print(result["after"],result["calls"],result["usd"])
