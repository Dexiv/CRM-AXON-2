"""Offline reconciliation of both frozen series, exact code and visible dialogue."""
from decimal import Decimal
from hashlib import sha256
from math import ceil
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile
import json
import sys

import recheck44 as repeat
import diagnose44
from recheck44 import first, base, pilot, scenarios, require, visible, OUT

ROOT = OUT.parents[1]
REPORT = OUT/"report44.json"
DIALOGUES = OUT/"Диалоги-0.44.md"


def verify_sources(meta, key):
    path = OUT/("sources-"+meta["code"][:12]+".zip")
    require(sha256(path.read_bytes()).hexdigest()==key, "source archive")
    with ZipFile(path) as bundle:
        def raw(n):
            return bundle.read(n).replace(b"\r\n",b"\n")
        names = sorted(n for n in bundle.namelist() if n in ("manage.py","requirements.txt")
                       or n.endswith(".py") and n.startswith(("axon/","architecture/","tools/")))
        checksum=sha256()
        for n in names:
            checksum.update(n.encode()+b"\0"+sha256(raw(n)).digest())
        require(checksum.hexdigest()==meta["code"],"archived source hash")
        for n in meta["scripts"]:
            require(raw("tests/"+n)==(ROOT/"tests"/n).read_bytes().replace(b"\r\n",b"\n"),"script drift")
        return {n:sha256(raw(n)).hexdigest() for n in names}


def audit():
    initial,one=repeat.history()
    locked=json.loads(repeat.PLAN.read_bytes())
    final=json.loads(repeat.TRIAL.read_bytes())
    with patch.object(base,"items",scenarios):
        here=repeat.plan()
    require(dict(here,code=locked["code"])==locked, "repeat plan")
    verify_sources(initial["plan"],"4eb619097a51e0b89b35f32161bd79f8c5765918073b3373c03ebfdb1d3688f9")
    files=verify_sources(locked,"fbef5e7fbe756e3cdce71021dccf6bc0760f9e7f1841eae155881cba77a58850")
    local={n:sha256((ROOT/n).read_bytes().replace(b"\r\n",b"\n")).hexdigest() for n in files}
    changed=sorted(n for n in files if local[n]!=files[n])
    require(changed in ([],["axon/test_service42.py"]),"release changed")
    require(here["code"] in (locked["code"],"5280f0a39959fbce99c37ed98da8550a6969f480cba187175678be2b45904077"),
            "release code")
    repeat.check(json.loads(repeat.OFFLINE.read_bytes()),locked,False)
    two=repeat.check(final,locked,True)
    blind=json.loads((OUT/"blind44-key.json").read_bytes())
    for n,h in dict(blind["sources"], **{"blind44.md":blind["sheet_sha256"]}).items():
        require(sha256((OUT/n).read_bytes().replace(b"\r\n",b"\n")).hexdigest()==h,"blind copy")

    diagnostic,three=diagnose44.previous_run()
    traced=json.loads(diagnose44.TRIAL.read_bytes())
    with patch.object(base,"items",diagnose44.cases):
        extra=diagnose44.plan()
    require(extra==json.loads(diagnose44.PLAN.read_bytes()),"diagnostic plan")
    diagnose44.check(json.loads(diagnose44.OFFLINE.read_bytes()),extra,False)
    four=diagnose44.check(traced,extra,True)
    lines=["# AXON 0.44 · Диалоги с первого обращения",
           "Синтетические данные. В квадратных скобках показаны действия тестового клиента. "
           "При отправке первой заявки контакт введён через форму. Время пауз задано на стенде. "
           "Суммы взяты из демонстрационных тарифов. Статус рассмотрения не подтверждает бронь или запись."]
    summary=dict(code=here["code"], changed=changed, models=locked["models"], profiles=locked["profiles"],
                 budget=locked["budget_usd"], runs={}, calls=0)
    for title,data,stats,revised in (("Повторная серия",final,two,True),("Первая серия",initial,one,False),
                                     ("Диагностика с ошибкой привязки события",diagnostic,three,True),
                                     ("Контроль после исправления наблюдателя",traced,four,True)):
        lines.append("## "+title)
        name="trace" if data is traced else "diagnostic" if data is diagnostic else "repeat" if revised else "first"
        if data is diagnostic:
            lines.append("Наблюдатель читал причину из первого события. Причины решений этой серии исключены. "
                         "Сохранены реплики, режимы чатов, результаты попыток и затраты.")
        summary["runs"][name]=dict(code=data["plan"]["code"], hash=pilot.digest(data), scores=stats)
        for n,rows in data["rows"].items():
            times=[]
            score=stats[n]
            score.update(journeys=0, controls=0, local_rejections=0, handoffs=0, actions=0, steps=0,
                         model_turns=0, replay_checks=0, issues=[],display_issues=[])
            bank=(diagnose44.cases() if data is traced else diagnose44.prior_cases()
                  if data is diagnostic else scenarios())
            for c,r in zip(bank,rows,strict=True):
                result="пройден" if r["completed"] else r["error"]
                lines.append(f"### {c['id']} · {locked['models'][n]} · {result}")
                if r["completed"]:
                    score["journeys" if c["new"] else "controls"]+=1
                else:
                    score["issues"].append([c["id"],result])
                for i,s in enumerate(r["steps"],1):
                    score["steps"]+=1
                    score["handoffs"]+=int(s["mode"]=="waiting")
                    score["replay_checks"]+=int(s["duplicate"] is True)
                    if s["calls"]:
                        score["model_turns"]+=1
                        times.append(sum(call["ms"] for call in s["calls"]))
                    elif s["step"] in ("accept","confirm_intent","submit"):
                        score["actions"]+=1
                    elif s.get("reason")=="case_scope":
                        score["local_rejections"]+=1
                    if not visible(c,s,revised=revised):
                        score["display_issues"].append([c["id"],i])
                    if s["delay"]:
                        lines.append(f"*Пауза {s['delay']//60} мин.*")
                    lines.append(f"**Клиент** {s['text']}")
                    lines.append("**AXON** "+(s["reply"] or
                                 ("*Чат переведён в очередь. Поле ответа пустое.*" if s["mode"]=="waiting"
                                  else "*Ответ не получен.*")))
                if not r["completed"]:
                    lines.append("*Испытание остановлено на этом шаге.*")
            summary["calls"]+=score["calls"]
            score["model_turn_ms"]={str(q):sorted(times)[ceil(q*len(times)/100)-1] for q in (50,95)} if times else {}
    summary["usd"]=str(sum(Decimal(row["combined_usd"]) for row in four.values()))
    return summary,"\n\n".join(lines)+"\n"


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--write"]),"arguments")
    info,text=audit()
    if sys.argv[1:]:
        require(not REPORT.exists() and not DIALOGUES.exists(),"already written")
        with REPORT.open("x",encoding="utf8") as f:
            json.dump(info,f,ensure_ascii=False,indent=2)
        with DIALOGUES.open("x",encoding="utf8") as f:
            f.write(text)
    require(json.loads(REPORT.read_bytes())==info and DIALOGUES.read_text(encoding="utf8")==text,"report drift")
    print(json.dumps(info["runs"],ensure_ascii=False))
    print(info["calls"],info["usd"])
