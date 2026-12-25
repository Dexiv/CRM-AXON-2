"""Verify and combine two distinct revisions, keeping failures in their original panel."""
from decimal import Decimal
import json
import compare39
import return39
from audit39 import LOG, check, load


def review():
    base = compare39.compare()
    check(load("compare39") == base, "first trial")
    trial = load("return39")
    plan = return39.plan()
    check(load("returnPlan39")==plan,"follow-up plan")
    panels = return39.check(trial,plan,True)
    calls = base["calls"] + sum(p["calls"] for p in panels.values())
    total = sum(Decimal(p["combined"]) for p in panels.values())
    check(total == Decimal(base["usd"]) + sum(Decimal(p["cost"]) for p in panels.values())
          <= Decimal("0.10"), "total cost")
    report = dict(initial_code=base["code"], code=plan["code"], models=base["models"],
                  calls=calls, usd=str(total), checks={})
    lines = ["# AXON 0.39. Проверка возврата после исправления", "",
             "Первые два случая повторены после изменения правил обработки вопроса. Следующие два — новые формулировки с другими целями или числами. Это отдельный прогон. [Первая серия](Диалоги-0.39.md) сохранена вместе с ошибками.", "",
             "Запросы и заявки синтетические. Каждая модель читала сообщения через свой API. Реплики ниже сформировал сервер AXON. Действия остановлены на предложении пересчёта.", ""]
    for name,panel in panels.items():
        rows = trial["rows"][name]
        reference = load("returnOffline39")["rows"][name]
        lines.extend(["## "+plan["models"][name],""])
        check(all(r["id"]==p for r,p in zip(rows, plan["order"],strict=True)),"order")
        checks = dict(panel, controls=base["controls"][name]["passed"],
                      first_flows=base["journeys"][name]["completed"],
                      original_pair={r["id"]:r["completed"] for r in load("flow39")["rows"][name][7:9]},
                      repeated={r["id"]:r["completed"] for r in rows[:2]},
                      fresh={r["id"]:r["completed"] for r in rows[2:]}, different_text=[])
        for r,expected in zip(rows,reference,strict=True):
            lines.extend(["### "+r["id"]+(" · пройдено" if r["completed"] else " · сбой "+r["error"]),""])
            for i,step in enumerate(r["steps"]):
                if step["reply"]!=expected["steps"][i]["reply"]:
                    checks["different_text"].append([r["id"],step["step"]])
                lines.extend(["**Клиент**  \n"+step["text"], "", "**AXON**  \n"+step["reply"], ""])
        report["checks"][name]=checks
    return report,"\n".join(lines)


if __name__=="__main__":
    report, transcript = review()
    for name,content in (("summary39.json",json.dumps(report,ensure_ascii=False,indent=2)+"\n"),
                         ("Возврат-0.39.md",transcript)):
        path = LOG / name
        if path.exists():
            check(content==path.read_text("utf8"),"replay")
        else:
            with path.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(content)
    print(json.dumps(report,ensure_ascii=False))

