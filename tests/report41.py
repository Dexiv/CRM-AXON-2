"""Validate both frozen trials and render visible synthetic replies. No API calls."""
from decimal import Decimal
from hashlib import sha256
import json
from math import ceil
from unittest.mock import patch

import recheck41 as repeat
from stage41 import OUT, PANEL, base, require


def fingerprint(name):
    return sha256((OUT/name).read_bytes().replace(b"\r\n",b"\n")).hexdigest()


def verify_blind():
    mapping=repeat.read(OUT/"blind41-key.json")
    require(mapping["sources"]["trial41.json"]==fingerprint("trial41.json")
            and mapping["sheet_sha256"]==fingerprint("blind41.md"),"changed ballot")
    require(len(mapping["pairs"])==15 and not mapping["unpaired"],"missing pair")
    return mapping


def compare():
    original,first=repeat.history()
    second=repeat.read(repeat.TRIAL)
    with patch.object(base,"items",repeat.cases):
        plan=repeat.plan()
        require(plan==repeat.read(repeat.PLAN),"recheck plan")
        after=repeat.check(second,plan,True)
        repeat.check(repeat.read(repeat.OFFLINE),plan,False)
    with patch.object(base,"items",repeat.scenarios):
        repeat.prior.check(repeat.read(repeat.prior.OFFLINE),original["plan"],False)
    verify_blind()
    report=dict(code=plan["code"],initial_code=original["plan"]["code"],models=plan["models"],
                calls=0,usd=str(sum(Decimal(v["combined_usd"]) for v in after.values())),
                files={n:fingerprint(n) for n in ["plan41.json","offline41.json","trial41.json",
                       "recheckPlan41.json","recheckOffline41.json","recheck41.json","blind41.md","blind41-key.json"]},
                panels={"initial":first,"repeat":after})
    lines=["# AXON 0.41. Диалоги с реальными моделями","",
           "Клиенты, заявки и суммы учебные. Для каждого сценария CRM получила заранее подготовленные заявки. "
           "Модель интерпретировала сообщения, сервер проверял факты и формировал текст. "
           "Статус относится к автоматическим критериям. На первом несоответствии сценарий останавливался.",""]
    for heading,record,results,bank in (("Первая серия",original,first,repeat.scenarios()),
                                        ("Повтор и новые случаи",second,after,repeat.cases())):
        lines.extend(["## "+heading, "", "Код `"+record["plan"]["code"][:12]+"`.", ""])
        for name in PANEL:
            rows=record["rows"][name]
            stats=results[name]
            report["calls"]+=stats["calls"]
            steps=[s for row in rows for s in row["steps"]]
            codes=[check["code"] for s in steps for check in s["checks"]]
            ms=sorted(sum(c["ms"] for c in s["calls"]) for s in steps)
            stats.update(missing=sum(len(r["turns"]) for r in bank)-len(steps),
                         p50_ms=ms[ceil(.50*len(ms))-1],p95_ms=ms[ceil(.95*len(ms))-1],
                         third_reads=sum(len(s["calls"])==3 for s in steps),
                         conflict_checks=codes.count("current_check"),resolved=codes.count("current_verified"),
                         duplicates=sum(s["duplicate"] for s in steps),
                         questions=sum(s["intent"]=="clarify" for s in steps),
                         unnecessary_questions=sum(r["error"]=="extra_question" for r in rows))
            lines.extend(["### "+plan["models"][name],""])
            for case,row in zip(bank,rows,strict=True):
                flag="пройдено" if row["completed"] else "не зачтено · "+row["error"]
                lines.extend([f"#### {row['id']} · {flag}", ""])
                for step in row["steps"]:
                    lines.extend(["**Клиент**  \n"+step["text"],"","**AXON**  \n"+step["reply"],""])
                    if len(step["calls"])==3:
                        lines.extend(["*Три обращения к модели за этот ход.*",""])
                if row["error"]:
                    last=row["steps"][-1]
                    expected=case["turns"][len(row["steps"])-1]
                    lines.extend(["*Ожидалось действие* `"+expected["script"]["intent"]+
                                  "`. *Коды проверки* "+(", ".join(c["code"] for c in last["checks"]) or "нет")+".",""])
    require(Decimal(report["usd"])<=Decimal("0.10"),"aggregate budget")
    return report,"\n".join(lines)


if __name__=="__main__":
    report,transcript=compare()
    for name,data in (("report41.json",json.dumps(report,ensure_ascii=False,indent=2)+"\n"),
                      ("Диалоги-0.41.md",transcript)):
        path=OUT/name
        if path.exists():
            require(path.read_text("utf8")==data,"cannot reproduce "+name)
        else:
            with path.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(data)
    print(report["calls"],report["usd"],report["panels"])

