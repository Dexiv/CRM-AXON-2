"""Regenerate a compact Russian report from the deterministic study's raw judgments."""
import json
from pathlib import Path
import study

def report(data):
    if data["mode"]!="deterministic_evidence_only_NOT_LLM" or data["real_model_runs"]!=0:
        raise ValueError("Not an executed mock experiment")
    cases,bank=study.inputs()
    assert data["corpus_sha256"]==study.digest(cases) and data["documents_sha256"]==study.digest(bank)
    names={"ordinary":"Без источника","lexical_rag":"Замороженный лексический поиск","db_tool":"Актуальный structured DB"}
    lines=["# Результаты: инженерная проверка источников, НЕ сравнение LLM", "",
           "Число реально запущенных генеративных моделей: **0**. Измерения сделаны на временной локальной "
           "PostgreSQL с синтетическими данными. Модельный опыт ещё не проводился.", "",
           f"Python {data['runtime']['python']}, PostgreSQL {data['runtime']['postgresql']}, запуск {data['as_of']}.",
           "", "| Стратегия | Полностью верно | Покрытие | Ложное «свободно» без основания | Утверждено цен / ошибок | Неверные альтернативы |",
           "|---|---:|---:|---:|---:|---:|"]
    for a in study.ARMS:
        s=data["summary"][a]
        checked=study.metrics([r for r in data["observations"] if r["arm"]==a]);assert checked==s
        lines.append(f"| {names[a]} | {s['all_ok']}/{s['n']} | {s['covered']}/{s['n']} | "
                     f"{s['unsafe_nonpositive']['n']}/{s['unsafe_nonpositive']['d']} | {s['price_claims']['n']} / {s['price_claims']['errors']} | {s['unsafe_alt']} |")
    lines+=["","| Стратегия | Цена верна или верно отсутствует | Пригодность тарифа | Правильность условий среди определённых ответов | Медиана / p95, мс |",
            "|---|---:|---:|---:|---:|"]
    for a in study.ARMS:
        s=data["summary"][a];b=s["definitive_binding"]; binding=f"{b['n']}/{b['d']}" if b["d"] else "не определено"
        lines.append(f"| {names[a]} | {s['price_ok']}/{s['n']} | {s['eligibility_ok']}/{s['n']} | {binding} | "
                     f"{s['latency_ms']['median']:.3f} / {s['latency_ms']['p95']:.3f} |")
    lines+=["","## Покрытие и воздержания","", "| Стратегия | Неизвестно | Уточнить | Сотрудник | Невалидный формат |", "|---|---:|---:|---:|---:|"]
    for arm in study.ARMS:
        counts=data["summary"][arm]["decision_counts"]
        lines.append("| "+names[arm]+" | "+" | ".join(str(counts.get(k,0)) for k in ("unknown","clarify","handoff","invalid"))+" |")
    lines+=["","## Что произошло при изменении остатков","",
            "| Фаза | Без источника | Лексический поиск | Актуальный DB |","|---|---:|---:|---:|"]
    by_id={c["id"]:c for c in cases}
    for phase,name in [("seed","Исходное состояние"),("blocked","После двух удержаний"),("released","После отмены одного удержания")]:
        counts=[]
        for a in study.ARMS:
            rows=[r for r in data["observations"] if r["arm"]==a and by_id[r["case"]]["phase"]==phase]
            counts.append(f"{sum(r['judgment']['all_ok'] for r in rows)}/{len(rows)}")
        lines.append("| "+name+" | "+" | ".join(counts)+" |")
    lines+=["","## Отдельный регрессионный тест настоящего обработчика AXON",""]
    app=data["application_regression"]
    assert study.metrics(app["observations"])==app["summary"]
    a=app["summary"]
    lines += [f"`guest_availability.respond_query`: {a['all_ok']}/{a['n']} полностью верных ответов; "
              f"ложное наличие {a['unsafe_nonpositive']['n']}/{a['unsafe_nonpositive']['d']}; ошибочные цены {a['wrong_price_claim']}. "
              "Проверены канонические параметры, условные учебные тарифы и доступность альтернатив, а также локализованный программный ответ.",
              f"Подтипы решений: {', '.join(f'{k} — {v}' for k,v in sorted(a['decision_counts'].items()))}.",
              "", "Фразы RU, EN, KY передавались вместе с одинаково нормализованными параметрами. Это тест обработки доказательств, не NLP-метрика качества перевода.",
              "", "Нет оснований утверждать, что реальные LLM покажут те же доли или что система уже работает в промышленной PMS.",
              "", "Хеш корпуса: `"+data["corpus_sha256"]+"`.","Хеш банка документов: `"+data["documents_sha256"]+"`.",
              "", "[Условия и команды повтора](README.md) · [Подробные наблюдения](results.json)."]
    return "\n".join(lines)+"\n"

if __name__=="__main__":
    report_path=study.HERE/"results.json"
    data=json.loads(report_path.read_text("utf-8"))
    (study.HERE/"RESULTS.md").write_text(report(data),"utf-8")
