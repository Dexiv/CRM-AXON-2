"""Read the immutable paired trial and show customer-visible output separately."""
import json
from decimal import Decimal
from hashlib import sha256
import audit39
import check_flow39
from audit39 import LOG, check, load


def compare():
    controls = audit39.run()
    flows = check_flow39.run(True)
    calls = sum(r["calls"] for panel in (controls,flows["results"]) for r in panel.values())
    files = ("plan39","trial39","report39","flowPlan39","flow39","flowOffline39")
    return dict(code=load("plan39")["code"], models=load("plan39")["models"],
                files={s:sha256((LOG/(s+".json")).read_bytes()).hexdigest() for s in files},
                controls=controls, journeys=flows["results"], calls=calls,
                usd=str(Decimal(flows["combined_usd"])))


def transcript():
    flow = load("flow39")
    lines = ["# AXON 0.39. Что видит клиент", "",
             "Синтетические обращения через тестовый HTTP-клиент Django. Модели выбирали намерение и ссылку на источник. Тексты ответов сформировал сервер. Согласие и пересчёт отправлял стенд отдельными командами. Реальных бронирований и списаний нет.", "",
             "В первых девяти примерах заявки уже поданы. В двух последних путь начинается с первого сообщения. После перерасчёта стенд явно выбирает исходную заявку для вопроса.", ""]
    for name,rows in flow["rows"].items():
        lines += ["## " + flow["models"][name], ""]
        for row in rows:
            lines += ["### " + row["id"] + (" · пройдено" if row["completed"] else " · сбой " + str(row["error"])), ""]
            for step in row["steps"]:
                if step["step"] == "accept":
                    lines += ["*Стенд подтвердил подачу заявки. Повтор принят без дублирования.*", ""]
                elif step["step"] == "confirm_intent":
                    lines += ["*Стенд подтвердил пересчёт. Создан черновик на " + step["price"] +
                              " KGS. Исходная заявка сохранена.*", ""]
                else:
                    lines += ["**Клиент**  \n"+step["text"], "", "**AXON**  \n"+step["reply"], ""]
                    if step.get("source"):
                        proof = step["source"]
                        lines += ["*Проверка источника — " + " / ".join(proof.values()) + ".*",""]
    return "\n".join(lines)


if __name__ == "__main__":
    result = compare()
    for file,content in (("compare39.json",json.dumps(result,indent=2,ensure_ascii=False)+"\n"),
                         ("Диалоги-0.39.md",transcript())):
        path = LOG / file
        if path.exists():
            check(path.read_text("utf8")==content,"different replay")
        else:
            with path.open("x",encoding="utf8",newline="\n") as stream:
                stream.write(content)
    print(result["calls"],result["usd"],result["journeys"])

