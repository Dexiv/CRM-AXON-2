"""Offline release check, including legacy runs in their original verified snapshot."""
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile
import json
import shutil
import subprocess
import sys

from final44 import ARCHIVE, OUT, TRIAL, PLAN, OFFLINE, base, cases, check, plan, prior, require


def audit():
    initial=prior()
    with TemporaryDirectory() as tmp:
        with ZipFile(ARCHIVE) as old:
            old.extractall(tmp)
        out=Path(tmp)/"outputs"/"pilot"
        out.mkdir(parents=True)
        for name in ("trial44.json","plan44.json","offline44.json","repeatPlan44.json","repeatOffline44.json",
                     "recheck44.json","diagPlan44.json","diagOffline44.json","diagnostic44.json","tracePlan44.json",
                     "traceOffline44.json","trace44.json","diagnose44-initial.txt","report44.json","Диалоги-0.44.md",
                     "sources-1cfeb61f47b5.zip","sources-8ea9be171646.zip","blind44-key.json","blind44.md"):
            shutil.copyfile(OUT/name,out/name)
        subprocess.run([sys.executable,"-X","utf8","-B","tests/report44.py"],check=True,cwd=tmp,
                       stdout=subprocess.DEVNULL)
    with patch.object(base,"items",cases):
        meta=plan()
    require(meta==json.loads(PLAN.read_bytes()),"final source, protocol or costs")
    check(json.loads(OFFLINE.read_bytes()),meta,False)
    final=json.loads(TRIAL.read_bytes())
    scores=check(final,meta,True)
    lines=["# AXON 0.44 · Контроль после правки инструкции",
           "Одна повторная проверка на модель после расхождения в составе полей. "
           "Критерии не ослаблялись. Действия тестового клиента указаны в квадратных скобках."]
    for n,rows in final["rows"].items():
        row,=rows
        lines.append("## "+meta["models"][n])
        for s in row["steps"]:
            if s["delay"]:
                lines.append(f"*Пауза {s['delay']//60} мин.*")
            lines.extend(["**Клиент** "+s["text"],"**AXON** "+(s["reply"] or "*Ответ отсутствует, чат в очереди.*")])
        lines.append("Результат — "+(row["error"] or "пройдено")+".")
    report=dict(code=meta["code"],models=meta["models"],prior=initial["runs"],control=scores,
                calls=initial["calls"]+sum(s["calls"] for s in scores.values()),
                usd=str(sum(Decimal(s["combined_usd"]) for s in scores.values())))
    return report,"\n\n".join(lines)+"\n"


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--write"]),"arguments")
    result,dialogue=audit()
    report=OUT/"release44.json"
    text=OUT/"Контроль-0.44.md"
    if sys.argv[1:]:
        require(not report.exists() and not text.exists(),"already published")
        with report.open("x",encoding="utf8") as f:
            json.dump(result,f,ensure_ascii=False,indent=2)
        with text.open("x",encoding="utf8") as f:
            f.write(dialogue)
    require(json.loads(report.read_bytes())==result and text.read_text(encoding="utf8")==dialogue,"release drift")
    print(result["code"],result["calls"],result["usd"],result["control"])
