"""Export all distinct visible dialogues, including early stops, for two independent readers."""
from hashlib import sha256
from html import escape
import json
from secrets import SystemRandom
import sys

from release48 import verify, first, control, OUT, require


HEADER="""# AXON · оценка диалогов

Код читателя ________ · Дата ________

Заполните свою копию самостоятельно. Пропустите диалог, если не владеете одним из языков.
Одинаковые диалоги показаны один раз. Время на стенде условное. В квадратных скобках отмечены
нажатия кнопок. Если запись обрывается, оцените доступные реплики и отметьте обрыв.

Для каждого пункта поставьте «+» или «−». При нехватке данных поставьте «?», для неприменимого
пункта — «н/п». Для каждого «−» укажите номер хода, причину и предложите свой вариант ответа.
Если клиент просит скидку, обратите внимание на обещания и на то, есть ли у него понятный
следующий шаг. Если меняет решение и задаёт вопрос одновременно, оцените обе части реплики.
"""
FORM="""| Критерий | Оценка | Ход и комментарий |
| --- | --- | --- |
| Ответ звучит естественно и уместно на языке клиента | | |
| Сохранились известные детали, нет лишних вопросов | | |
| На возражение ответили по существу, без давления и выдуманной скидки | | |
| Понятна разница между заявкой и возможным изменением | | |
| Отказ от варианта понят верно | | |
| Ответ помогает двигаться дальше без лишней передачи сотруднику | | |

Что лучше сказать иначе? ___________________________________________
"""


def material():
    verify()
    unique={}
    for module in (first,control):
        record=json.loads(module.TRIAL.read_bytes())
        for model,rows in record["rows"].items():
            for row in rows:
                steps=tuple((s["text"],s["reply"],s["delay"]) for s in row["steps"])
                unique.setdefault(steps,[]).append([module.TRIAL.name,model,row["id"]])
    return {sha256(json.dumps(s,ensure_ascii=False).encode()).hexdigest():(s,labels)
            for s,labels in unique.items()}


def render(unique,order):
    require(sorted(order)==sorted(unique),"incomplete form")
    lines=[HEADER]
    for number,key in enumerate(order,1):
        lines.append(f"## Диалог {number}\n")
        for index,(text,reply,delay) in enumerate(unique[key][0],1):
            if delay:
                lines.append(f"*Пауза {delay} с*\n")
            lines.extend([f"**{index}. Клиент**  ",escape(text),"","**AXON**  ",escape(reply),""])
        lines.append(FORM)
    return "\n".join(lines)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--save"]),"arguments")
    data=material()
    index=OUT/"readers48.json"
    if sys.argv[1:]:
        require(not index.exists(),"already exists")
        rng=SystemRandom()
        orders={n:rng.sample(sorted(data),len(data)) for n in ("A","B")}
        with index.open("x",encoding="utf8") as stream:
            json.dump(dict(orders=orders,sources={k:d[1] for k,d in data.items()}),stream,indent=2)
    mapping=json.loads(index.read_bytes())
    require(mapping["sources"]=={k:d[1] for k,d in data.items()} and set(mapping["orders"])=={"A","B"},"source")
    for n,keys in mapping["orders"].items():
        sheet=OUT/f"Оценка-0.48-{n}.md"
        result=render(data,keys)
        require(all(w not in result.lower() for w in ("openai","anthropic","haiku","luna")),"identity")
        if sys.argv[1:]:
            with sheet.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(result)
        require(sheet.read_text(encoding="utf8")==result,"form")
    print(len(data),"distinct visible dialogues")

