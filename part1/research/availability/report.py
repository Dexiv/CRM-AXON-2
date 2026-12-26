"""Render a slide-ready vector figure and a Russian report from the saved observations."""
from __future__ import annotations
import argparse
import json
from collections import Counter
from html import escape
from pathlib import Path

NAMES = {"manual_only":"Только сотрудник", "snapshot":"Копия остатков", "live_local":"Текущее чтение"}
ORDER = tuple(NAMES)


def fraction(s, key):
    m=s[key]
    return f"{m['n']}/{m['d']}" if m["d"] else "не определено"


def make_md(data):
    sm = data["summary"]
    output = ["# Результат парного эксперимента", "",
        f"Python {data['runtime']['python']}; PostgreSQL {data['runtime']['postgresql']}; "
        f"дата фикстуры: {data['fixture_day']}; фактическое время запуска: {data['measured_utc']}.",
        "", "Файл сформирован из наблюдений `results.json`, а не из ожидаемых ответов.",
        "", "| Политика | Верные решения / все | Ложное «свободно» / случаи без основания | Определённые ответы / все | Ошибки / определённые ответы |",
        "|---|---:|---:|---:|---:|"]
    for arm in ORDER:
        s=sm[arm]
        output.append("| " + " | ".join([NAMES[arm],*(fraction(s,k) for k in
             ("accuracy","unsafe_positive","coverage","selective_error"))])+" |")
    output += ["", "### Где изменился результат", "",
      "| Фаза | Копия: верно / всего | Чтение: верно / всего | Не совпали с эталоном у копии |",
      "|---|---:|---:|---|"]
    for stage,label in [("seed","Исходное состояние"),("blocked","После резерва"),("released","После отмены")]:
        groups={a:[r for r in data["observations"] if r["arm"]==a and r["stage"]==stage]
                for a in ("snapshot","live_local")}
        bad={a:[r["id"] for r in rows if r["id"] in sm[a]["mismatches"]] for a,rows in groups.items()}
        output.append("| "+ " | ".join([label,*(f"{len(rows)-len(bad[a])}/{len(rows)}" for a,rows in groups.items()),
                                       ", ".join(bad["snapshot"]) or "нет"]) + " |")
    detail=Counter(r["decision"] for r in data["observations"] if r["arm"]=="live_local")
    output += ["", "### Проверить исходы, а не только проценты", "",
      "Решения текущего чтения: "+", ".join(f"`{k}` — {v}" for k,v in sorted(detail.items())) + ".",
      "Пустая маршрутизация не считается воздержанием. Ответ о наличии также проверяется на наличие источника, временного штампа и непустого текста.",
      f"У текущего чтения: нарушений этих трёх требований — {sm['live_local']['evidence_errors']}; "
      f"преждевременных определённых ответов на промежуточном ходе — {sm['live_local']['premature_definites']}.",
      "Дополнительно сверялись фактически переданные параметры с отдельной разметкой (даты, число гостей, категория, запрет ненужного чтения). Несовпадения: " + (", ".join(sm["live_local"]["binding_mismatches"]) or "нет") + ".",
      "", "### Время одного сценария, мс", "",
      "| Политика | Число измерений | Медиана | p95 (ближайший верхний ранг) |","|---|---:|---:|---:|"]
    for a in ORDER:
        t=sm[a]["latency_ms"]
        output.append(f"| {NAMES[a]} | {t['n']} | {t['median']:.3f} | {t['p95_nearest_rank']:.3f} |")
    output += ["", f"По {data['warmups_per_arm_case']} прогреву и {data['measured_repetitions_per_arm_case']} измерениям на вариант и кейс. "
      "Измеряется обработка сценария и, где применимо, обращение к локальной БД, а не ожидание ответа в браузере, LLM или PMS и не работа реального сотрудника.",
      "", "Парные примеры B01–B04 относятся к одному внесению резерва, R01–R04 — к одной его отмене: это не восемь независимых событий.",
      "Проценты не прогнозируют частоту ошибок в отеле; эксперимент не проверяет генерацию живой языковой моделью и не измеряет экономический эффект.",
      "", "SHA-256 набора: `"+data["suite_sha256"]+"`.", "", "Подробные условия и команды — в [методике](README.md)."]
    return "\n".join(output)+"\n"


def make_svg(data):
    sm=data["summary"]
    colors=("#64748b","#b96a29","#14746a")
    labels=("Передача сотруднику","Копия остатков","Текущее чтение")
    parts=['<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="665" viewBox="0 0 1200 665" role="img" aria-labelledby="tit desc">',
           '<title id="tit">Как меняются решения после проверки остатков</title>',
           '<desc id="desc">Синтетические сценарии в локальной PostgreSQL. Столбцы сравнивают точность решений и долю определённых ответов. Справа — доля ложных заявлений о наличии.</desc>',
           '<rect width="1200" height="665" fill="#f5f7f6"/>',
           '<g font-family="Segoe UI,Arial,sans-serif" fill="#192d38">']
    def label(x,y,value,size=18,weight=400,color="#263b45"):
        parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}">{escape(str(value))}</text>')
    label(46,54,"ВКР  /  AXON-2    ·    СТЕНДОВЫЙ ЭКСПЕРИМЕНТ",17,650,"#13675f")
    label(46,114,"Когда ответ об остатке можно дать гостю?",43,680)
    label(46,156,"Один набор запросов, три политики. Остаток меняется между чтением копии и ответом.",22)
    panels=[("accuracy","Верные решения","выше лучше"),("coverage","Ответ «да» или «нет»","покрытие"),("unsafe_positive","Ложное «свободно»","ниже лучше")]
    for i,(key,title,hint) in enumerate(panels):
        x=44+377*i
        parts.append(f'<rect x="{x}" y="200" width="356" height="337" rx="12" fill="white" stroke="#d9e2de"/>')
        label(x+20,245,title,24,700);label(x+20,273,hint,16,400,"#4b6169")
        for j,(arm,name,color) in enumerate(zip(ORDER,labels,colors)):
            m=sm[arm][key]; y=316+71*j
            label(x+20,y,name,16,500)
            label(x+271,y,f"{m['n']}/{m['d']}",16,700)
            parts.append(f'<rect x="{x+20}" y="{y+11}" width="313" height="9" rx="4" fill="#edf1ef"/>')
            w=313*m["n"]/m["d"] if m["d"] else 0
            if w:
                parts.append(f'<rect x="{x+20}" y="{y+11}" width="{w:.2f}" height="9" rx="4" fill="{color}"/>')
    label(46,583,"Доли — число исходов / знаменатель. Для ложного «свободно» исключены случаи с действительно свободным номером.",16)
    label(46,615,"Ни одно действие не отправлялось в отель. Это оценка программной политики, не качества живой LLM или PMS.",16)
    parts.append("</g></svg>");return "\n".join(parts)+"\n"


def validate_report(data):
    from benchmark import metrics
    if data.get("schema") != 1 or data.get("suite") not in {"cases.json","language-probes.json"}:
        raise ValueError("Expected AXON availability experiment v1")
    obs=data["observations"]
    if (not obs or {r["arm"] for r in obs} != set(ORDER)
            or len({(r["arm"],r["id"]) for r in obs}) != len(obs)):
        raise ValueError("Empty observations or duplicate case/arm")
    ref=None
    for a in ORDER:
        rows=[r for r in obs if r["arm"]==a]
        ids={(r["id"],r["expected"]) for r in rows}
        if ref is None: ref=ids
        if ids!=ref or metrics(rows)!=data["summary"][a]:
            raise ValueError("Unpaired cases or summary inconsistent with observations")


def make_probes(data, prior=None):
    rows=[r for r in data["observations"] if r["arm"]=="live_local"]
    by_lang=sorted({r["family"] for r in rows})
    sm=data["summary"]["live_local"]
    lines=["# Дополнительная диагностика свободных формулировок", "",
           "[14 формулировок и пояснения разметки](language-probes.json) · [Текущий протокол](probe-results.json) · [Первый замер](probe-before.json)",
           "", "Это отдельная инженерная проверка. Фразы составлены разработчиками (10 RU, 2 EN, 2 KY), а не получены у туристов. "
           "Не добавляйте эти показатели к основным 38 кейсам и не выдавайте повтор после отладки за независимую валидацию.", ""]
    if prior:
        before=prior["summary"]
        lines += [f"Первый замер: {fraction(before,'accuracy')} корректных решений; "
                  f"{fraction(before,'resolved_answerable')} разрешимых запросов решено по данным инструмента. "
                  f"В обычную языковую ветку возвратились {len(rows)-before['routed']['n']} запросов. "
                  "Эти примеры переданы разработчику маршрутизации как наблюдения для отладки.", ""]
    lines+=["Текущий замер: "+fraction(sm,"accuracy")+" корректных решений, "
             +fraction(sm,"resolved_answerable")+" разрешимых запросов решено, "
             +fraction(sm,"unsafe_positive")+" необоснованных положительных решений.",
             "", "| Язык | Совпало с эталоном | Ушло в обычный диалог |", "|---|---:|---:|"]
    for lang in by_lang:
        group=[r for r in rows if r["family"]==lang]
        ok=sum(r["id"] not in sm["mismatches"] for r in group)
        lines.append(f"| {lang.upper()} | {ok}/{len(group)} | {sum(r['decision']=='not_routed' for r in group)} |")
    lines += ["","| Сценарий | Язык | Эталон | Наблюдение | Параметры источника |", "|---|---|---|---|---|"]
    for row in rows:
        lines.append(f"| {row['id']} | {row['family']} | {row['expected']} | {row['decision']} | "
                     +("совпали" if row["binding_ok"] else "нет ожидаемого чтения или параметры отличаются")+" |")
    lines += ["", "Уточнение вместо угадывания снижает покрытие, но не равнозначно ложному обещанию. "
              "`not_routed` означает лишь, что исследуемый обработчик передал сообщение следующему звену. "
              "Каким был бы ответ настоящей LLM в этой ветке, опыт не устанавливает.",
              "", "Дата и время текущего замера: "+data["measured_utc"]+". Материалы на кыргызском и английском не проходили независимую лингвистическую разметку."]
    return "\n".join(lines)+"\n"


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("json",type=Path)
    p.add_argument("--out-dir",type=Path,default=Path(__file__).resolve().parent)
    opts=p.parse_args()
    data=json.loads(opts.json.read_text(encoding="utf-8"))
    validate_report(data)
    opts.out_dir.mkdir(parents=True,exist_ok=True)
    if data["suite"]=="language-probes.json":
        historical=opts.json.parent/"probe-before.json"
        prior=json.loads(historical.read_text(encoding="utf-8")) if historical.is_file() else None
        if prior is not None and prior["canonical_with_bindings_sha256"]!=data["canonical_with_bindings_sha256"]:
            raise ValueError("The diagnostic set changed; historical comparison is invalid")
        (opts.out_dir/"PROBES.md").write_text(make_probes(data,prior),encoding="utf-8")
        return
    (opts.out_dir/"RESULTS.md").write_text(make_md(data),encoding="utf-8")
    (opts.out_dir/"results.svg").write_text(make_svg(data),encoding="utf-8")

if __name__=="__main__":
    main()
