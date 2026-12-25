"""Validate both frozen trials and render visible synthetic replies. No API calls."""
from decimal import Decimal
from hashlib import sha256
import json
from math import ceil
from unittest.mock import patch
from zipfile import ZipFile

import recheck43 as repeat
import blind43
from stage40 import OUT, PANEL, require
from stage43 import base


def fingerprint(name):
    return sha256((OUT/name).read_bytes().replace(b"\r\n",b"\n")).hexdigest()


def verify_blind():
    mapping=repeat.read(OUT/"blind43-key.json")
    require(mapping["sources"]["trial43.json"]==fingerprint("trial43.json")
            and mapping["sheet_sha256"]==fingerprint("blind43.md"),"changed ballot")
    require(len(mapping["pairs"])==14 and not mapping["unpaired"],"missing pair")
    data={n:blind43.index(rows) for n,rows in repeat.read(repeat.prior.TRIAL)["rows"].items()}
    require({v["id"] for v in mapping["pairs"].values()}==set(data["openai"])==set(data["anthropic"]),"pair key")
    parts=[blind43.HEADER]
    # Independent blind readers (customer and sales). Both returned the same choices.
    picks={4:"A",12:"B",13:"B"}
    totals=dict(openai=0,anthropic=0,tie=0)
    for i in range(1,15):
        pair=mapping["pairs"][str(i)]
        parts.append(f"## Пара {i}")
        require({pair[letter]["provider"] for letter in "AB"}==set(PANEL),"sides")
        require(pair["common"]==min(len(data[n][pair["id"]]) for n in PANEL),"common prefix")
        for letter in "AB":
            side=pair[letter]
            steps=data[side["provider"]][pair["id"]]
            require(side["file"]=="trial43.json" and side["turns"]==len(steps),"pair length")
            parts.extend([f"### {letter}",blind43.dialog(steps[:pair["common"]])])
        parts.append(blind43.BALLOT)
        totals[pair[picks[i]]["provider"] if i in picks else "tie"]+=1
    require("\n\n".join(parts)==(OUT/"blind43.md").read_text("utf8"),"rendered ballot")
    return dict(readers=["AI_customer","AI_sales"],per_reader=totals,
                choices=[picks.get(i,"=") for i in range(1,15)])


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
    verify_build(original["plan"],"bd4fa8070d0e709df1f1840782a6dad6a030f2c6ddb4ef247c9fa54e8dfa5b73")
    second=repeat.read(repeat.TRIAL)
    with patch.object(base,"items",repeat.cases):
        current=repeat.plan()
        plan=repeat.read(repeat.PLAN)
        verify_build(plan,"d4b3e00ae2432f637696bb5e30b666c59726f568b3bd25bc4d83580dd095be50")
        require((current|{"code":plan["code"]})==plan,"recheck plan")
        after=repeat.check(second,plan,True)
        repeat.check(repeat.read(repeat.OFFLINE),plan,False)
    with patch.object(base,"items",repeat.scenarios):
        repeat.prior.check(repeat.read(repeat.prior.OFFLINE),original["plan"],False)
    import final43
    last=repeat.read(final43.TRIAL)
    with patch.object(base,"items",final43.cases):
        final_plan=repeat.read(final43.PLAN)
        verify_build(final_plan,"cd9dd6c55bc0f41ecb5f4f2c28f925e13797911ff2e561b3acf223a0d2151fb9")
        expected=final43.plan()
        # Only the test import order and this offline verification changed.
        # Check the measured snapshot before accepting the two named differences.
        with ZipFile(OUT/("sources-"+final_plan["code"][:12]+".zip")) as snapshot:
            script=snapshot.read("tests/report43.py").replace(b"\r\n",b"\n")
            expected["scripts"]["report43.py"]=sha256(script).hexdigest()
            root=OUT.parents[1]
            runtime=[root/"manage.py",root/"requirements.txt"]
            for folder in ("axon","tools","architecture"):
                runtime.extend((root/folder).rglob("*.py"))
            changed=[p.relative_to(root).as_posix() for p in runtime
                     if snapshot.read(p.relative_to(root).as_posix()).replace(b"\r\n",b"\n")
                     !=p.read_bytes().replace(b"\r\n",b"\n")]
            require(changed==["axon/test_consult39.py"],"unexpected code difference")
        require((expected|{"code":final_plan["code"]})==final_plan,"final plan")
        end=final43.check(last,final_plan,True)
        final43.check(repeat.read(final43.OFFLINE),final_plan,False)
    report=dict(code=current["code"],measured_repeat=plan["code"],measured_final=final_plan["code"],
                initial_code=original["plan"]["code"],
                models=plan["models"],blind=verify_blind(),
                calls=0,usd=str(sum(Decimal(v["combined_usd"]) for v in end.values())),
                files={n:fingerprint(n) for n in ["plan43.json","offline43.json","trial43.json",
                       "finalPlan43.json","finalOffline43.json","final43.json",
                       "recheckPlan43.json","recheckOffline43.json","recheck43.json","blind43.md","blind43-key.json"]},
                panels={"initial":first,"repeat":after,"final":end})
    lines=["# AXON 0.43. Диалоги с реальными моделями","",
           "Первая серия включает 12 новых диалогов и 2 контрольных. Семь сценариев повторены после правок. "
           "Для одного расчёта дополнительно проверен режим без правок, для другого — согласие на черновик.","",
           "Клиенты, заявки и суммы учебные. Для каждого сценария CRM получила заранее подготовленные заявки. "
           "Модель интерпретировала сообщения, сервер проверял факты и формировал текст. "
           "Статус относится к автоматическим критериям. На первом несоответствии сценарий останавливался.",""]
    for heading,record,results,bank in (("Первая серия",original,first,repeat.scenarios()),
                                        ("Повтор на выбранных сценариях",second,after,repeat.cases()),
                                        ("Контрольный диалог после исправлений",last,end,final43.cases())):
        rehearsal=repeat.read(repeat.prior.OFFLINE if record is original else
                              repeat.OFFLINE if record is second else final43.OFFLINE)
        lines.extend(["## "+heading, "", "Код `"+record["plan"]["code"][:12]+"`.", ""])
        for name in PANEL:
            rows=record["rows"][name]
            stats=results[name]
            stats["new_passed"]=sum(row["completed"] for row in rows if "_43_" in row["id"])
            stats["new_total"]=sum("_43_" in row["id"] for row in rows)
            stats["language_switch_errors"]=sum(s["language"]!=t["script"]["voice"].split(":")[0]
                for row,case in zip(rows,bank,strict=True) for s,t in zip(row["steps"],case["turns"]))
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
                         equivalent_estimates=codes.count("estimate_equivalent"),verified_reviews=codes.count("current_verified"),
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
    for name,data in (("report43.json",json.dumps(report,ensure_ascii=False,indent=2)+"\n"),
                      ("Диалоги-0.43.md",transcript)):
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
