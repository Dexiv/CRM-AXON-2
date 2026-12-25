"""Read-only recomputation and synthetic customer transcripts for the two 0.40 panels."""
from decimal import Decimal
import json
from unittest.mock import patch

import check_stage40 as independent
import recheck40 as repeat
import stage40 as first
from stage40 import OUT, PANEL, pilot, require


def load(name):
    return json.loads((OUT/(name+"40.json")).read_bytes())


def compare():
    original=repeat.history()
    pair=load("recheck")
    require(independent.digest(load("plan")) == independent.PLAN, "first plan changed")
    require(independent.digest(pair) == "dc62716c9806bbb0b8130566d53f83b34562574e39b3f0906c886f2ec9a6e082",
            "follow-up record changed")
    before=first.check(original,load("plan"),True)
    with patch.object(first, "items", repeat.cases):
        # Historical replay checks the pinned revision instead of silently
        # attributing old responses to the latest server.
        plan=load("recheckPlan")
        require(independent.digest(plan) == "02aeccee91ab1eb9eaf46b64af3377e08994d0ed631b51c85abfe2793e9dcc3a",
                "follow-up plan changed")
        current=repeat.plan()
        require(current.keys()==plan.keys() and all(current[k]==plan[k] for k in plan if k!="code"),
                "changed follow-up")
        after=repeat.checked(pair,plan,True)
    output=dict(initial_code=original["plan"]["code"],code=plan["code"],models=plan["models"],
                calls=0,usd=str(sum(Decimal(s["combined_usd"]) for s in after.values())),
                panels={},files={n:pilot.file_hash(OUT/(n+"40.json"))
                    for n in ("plan","offline","trial","recheckPlan","recheckOffline","recheck")})
    require(Decimal(output["usd"])<=Decimal("0.10"),"budget")
    lines=["# AXON 0.40. Реплики клиентов и ответы сервера","",
           "Учебные диалоги. Внешние модели интерпретировали текст. AXON выбирал ответ из профиля или рассчитывал сумму. "
           "Действия тестового стенда с согласием отмечены отдельно. Знак «пройдено» относится ко всем критериям, включая число чтений в прямых проверках.",""]
    for group,record,reference,results in (("Первая серия",original,load("offline"),before),
                                           ("Повтор после исправления",pair,load("recheckOffline"),after)):
        lines.extend(["## "+group, ""])
        output["panels"][group]=results
        for name in PANEL:
            stats=results[name]
            lines.extend(["### "+plan["models"][name],""])
            rows=record["rows"][name]
            stats.update(planned=len(rows),answers=0,exact=0,missed=0,handed_off=0,changed={})
            output["calls"]+=stats["calls"]
            for row,expected in zip(rows,reference["rows"][name],strict=True):
                require(row["id"]==expected["id"],"pairing")
                different=independent.audit_row(row,expected)
                if different:
                    stats["changed"][row["id"]]=different
                visible=sum("reply" in s for s in row["steps"])
                stats["answers"]+=visible
                stats["exact"]+=visible-len(different)
                stats["missed"]+=sum("reply" in s for s in expected["steps"])-visible
                stats["handed_off"]+=sum(s.get("mode")=="waiting" for s in row["steps"])
                title="пройдено" if row["completed"] else "не зачтено ("+row["error"]+")"
                lines.extend(["#### "+row["id"]+" · "+title,""])
                for index,step in enumerate(row["steps"],1):
                    if "reply" in step:
                        lines.extend(["**Клиент**  \n"+step["text"],"","**AXON**  \n"+step["reply"],""])
                        if index in different:
                            lines.extend(["*Проверка. Ожидался другой текст.*",""])
                        elif row["error"]=="source_or_reads" and index==len(row["steps"]):
                            lines.extend(["*Текст совпал. Число вызовов модели — "+str(len(step["calls"]))+
                                          ". Привязка к источнику "+("проверена." if step["bound"] else "не прошла проверку.")+"*",""])
                    elif step["step"]=="accept":
                        lines.extend(["*Стенд подтвердил подачу заявки.*",""])
                    elif step["step"]=="confirm_intent":
                        lines.extend(["*Стенд запросил черновик с перерасчётом. Сумма — "+step["price"]+" KGS.*",""])
    return output,"\n".join(lines)


if __name__=="__main__":
    report,transcript=compare()
    for filename,content in (("report40.json",json.dumps(report,ensure_ascii=False,indent=2)+"\n"),
                             ("Диалоги-0.40.md",transcript)):
        path=OUT/filename
        if path.exists():
            require(path.read_text("utf8")==content,"replay changed")
        else:
            with path.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(content)
    print(report["calls"],report["usd"])
    for group,scores in report["panels"].items():
        print(group,scores)

