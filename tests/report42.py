"""Validate both frozen trials and render visible synthetic replies. No API calls."""
from decimal import Decimal
from hashlib import sha256
import json
from math import ceil
from unittest.mock import patch
from zipfile import ZipFile

import recheck42 as repeat
import blind42
from stage40 import OUT, PANEL, require
from stage42 import base


def fingerprint(name):
    return sha256((OUT/name).read_bytes().replace(b"\r\n",b"\n")).hexdigest()


def verify_blind():
    mapping=repeat.read(OUT/"blind42-key.json")
    require(mapping["sources"]["trial42.json"]==fingerprint("trial42.json")
            and mapping["sheet_sha256"]==fingerprint("blind42.md"),"changed ballot")
    require(len(mapping["pairs"])==18 and not mapping["unpaired"],"missing pair")
    data={n:blind42.index(rows) for n,rows in repeat.read(repeat.prior.TRIAL)["rows"].items()}
    require({v["id"] for v in mapping["pairs"].values()}==set(data["openai"])==set(data["anthropic"]),"pair key")
    parts=[blind42.HEADER]
    # Independent blind readers (customer and sales). Both returned the same choices.
    picks={3:"A",5:"A",10:"A",16:"B",17:"A",18:"B"}
    totals=dict(openai=0,anthropic=0,tie=0)
    for i in range(1,19):
        pair=mapping["pairs"][str(i)]
        parts.append(f"## Пара {i}")
        require({pair[letter]["provider"] for letter in "AB"}==set(PANEL),"sides")
        require(pair["common"]==min(len(data[n][pair["id"]]) for n in PANEL),"common prefix")
        for letter in "AB":
            side=pair[letter]
            steps=data[side["provider"]][pair["id"]]
            require(side["file"]=="trial42.json" and side["turns"]==len(steps),"pair length")
            parts.extend([f"### {letter}",blind42.dialog(steps[:pair["common"]])])
        parts.append(blind42.BALLOT)
        totals[pair[picks[i]]["provider"] if i in picks else "tie"]+=1
    require("\n\n".join(parts)==(OUT/"blind42.md").read_text("utf8"),"rendered ballot")
    return dict(readers=["AI_customer","AI_sales"],per_reader=totals,
                choices=[picks.get(i,"=") for i in range(1,19)])


def verify_build(plan, expected_hash):
    path=OUT/("sources-"+plan["code"][:12]+".zip")
    require(sha256(path.read_bytes()).hexdigest()==expected_hash,"snapshot checksum")
    digest=sha256()
    with ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            if (name in ("manage.py","requirements.txt") or
                    name.endswith(".py") and name.startswith(("axon/","architecture/","tools/"))):
                data=archive.read(name).replace(b"\r\n",b"\n")
                digest.update(name.encode()+b"\0"+sha256(data).digest())
    require(digest.hexdigest()==plan["code"],"archived code")


def compare():
    original,first=repeat.history()
    verify_build(original["plan"],"8eacac9dd135e26f80589884156353b4abe5ac5921bc778ebc9f139e27e46556")
    second=repeat.read(repeat.TRIAL)
    with patch.object(base,"items",repeat.cases):
        current=repeat.plan()
        plan=repeat.read(repeat.PLAN)
        verify_build(plan,"5596bc1e1fb975483a3b9a781773e56414a06419dbbb6a83f7cfd03ffd1e5711")
        require((current|{"code":plan["code"]})==plan,"recheck plan")
        after=repeat.check(second,plan,True)
        repeat.check(repeat.read(repeat.OFFLINE),plan,False)
    with patch.object(base,"items",repeat.scenarios):
        repeat.validate(repeat.prior,repeat.read(repeat.prior.OFFLINE),original["plan"],False)
    report=dict(code=current["code"],measured_repeat=plan["code"],initial_code=original["plan"]["code"],
                models=plan["models"],blind=verify_blind(),
                calls=0,usd=str(sum(Decimal(v["combined_usd"]) for v in after.values())),
                files={n:fingerprint(n) for n in ["plan42.json","offline42.json","trial42.json",
                       "recheckPlan42.json","recheckOffline42.json","recheck42.json","blind42.md","blind42-key.json"]},
                panels={"initial":first,"repeat":after})
    lines=["# AXON 0.42. Диалоги с реальными моделями","",
           "После двух серий добавлены локальные проверки обрыва на третьем чтении и контекста расчёта. "
           "Версия `"+current["code"][:12]+"` проверена отдельно без платных запросов.","",
           "Клиенты, заявки и суммы учебные. Для каждого сценария CRM получила заранее подготовленные заявки. "
           "Модель интерпретировала сообщения, сервер проверял факты и формировал текст. "
           "Статус относится к автоматическим критериям. На первом несоответствии сценарий останавливался.",""]
    for heading,record,results,bank in (("Первая серия",original,first,repeat.scenarios()),
                                        ("Повтор на выбранных сценариях",second,after,repeat.cases())):
        rehearsal=repeat.read(repeat.prior.OFFLINE if record is original else repeat.OFFLINE)
        lines.extend(["## "+heading, "", "Код `"+record["plan"]["code"][:12]+"`.", ""])
        for name in PANEL:
            rows=record["rows"][name]
            stats=results[name]
            # Differences are review leads. Alternate wording can be perfectly valid.
            stats["review_wording"]=[
                dict(case=row["id"],turn=i,reference=expected["reply"],actual=step["reply"])
                for row,ref in zip(rows,rehearsal["rows"][name],strict=True)
                for i,(step,expected) in enumerate(zip(row["steps"],ref["steps"]),1)
                if step["reply"]!=expected["reply"]]
            report["calls"]+=stats["calls"]
            steps=[s for row in rows for s in row["steps"]]
            codes=[check["code"] for s in steps for check in s["checks"]]
            ms=sorted(sum(c["ms"] for c in s["calls"]) for s in steps)
            stats.update(missing=sum(len(r["turns"]) for r in bank)-len(steps),
                         p50_ms=ms[ceil(.50*len(ms))-1],p95_ms=ms[ceil(.95*len(ms))-1],
                         third_reads=sum(len(s["calls"])==3 for s in steps),
                         conflict_checks=codes.count("current_check"),resolved=codes.count("current_verified"),
                         duplicates=sum(s["duplicate"] for s in steps),
                         context_delivered=sum(s["context_ok"] for s in steps),
                         questions=sum(s["intent"]=="clarify" for s in steps),
                         unnecessary_questions=sum(r["error"]=="extra_question" for r in rows))
            lines.extend(["### "+plan["models"][name],""])
            for case,row in zip(bank,rows,strict=True):
                flag="пройдено" if row["completed"] else "не зачтено · "+row["error"]
                lines.extend([f"#### {row['id']} · {flag}", ""])
                for step in row["steps"]:
                    lines.extend(["**Клиент**  \n"+step["text"],"","**AXON**  \n"+step["reply"],""])
                    if step["reason"]!="interpreted":
                        lines.extend(["*Основание ответа* `"+step["reason"]+"`.",""])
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
    for name,data in (("report42.json",json.dumps(report,ensure_ascii=False,indent=2)+"\n"),
                      ("Диалоги-0.42.md",transcript)):
        path=OUT/name
        if path.exists():
            require(path.read_text("utf8")==data,"cannot reproduce "+name)
        else:
            with path.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(data)
    print(report["calls"],report["usd"])
    for phase,panel in report["panels"].items():
        for model,stats in panel.items():
            print(phase,model,{k:v for k,v in stats.items() if k!="review_wording"})
