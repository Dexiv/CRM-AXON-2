"""Independent Russian display checks for the revised journey44 fixtures.

Use alongside the business state and source checks. The expected text comes
from the test case and pinned fixture prices, never from the recorded quote.
"""
from datetime import date


_QUESTIONS = {
    "hotel": {
        "check_in": "Когда планируете заехать?",
        "check_out": "Какая дата выезда с учётом года?",
        "adults": "Сколько взрослых приедет?",
        "children_ages": "Если с вами будут дети, сколько лет каждому?",
        "rooms": "Уточните, пожалуйста, «Номера».",
        "category": "Уточните, пожалуйста, «Категория».",
    },
    "sport": {
        "kind": "Вас интересует разовое посещение или абонемент?",
        "participants": "Сколько человек планирует прийти?",
        "service": "Уточните, пожалуйста, «Услуга».",
        "session_id": "Уточните, пожалуйста, «Код занятия».",
    },
}


def valid_question(profile, asked, reply) -> bool:
    """One ordinary missing field. No pending year, conflict or private form."""
    return (isinstance(profile, str) and isinstance(asked, str) and isinstance(reply, str)
            and _QUESTIONS.get(profile, {}).get(asked) == reply)


def _kgs(value):
    return format(value, ",d").replace(",", " ") + " KGS"


def _hotel(facts):
    required = {"check_in", "check_out", "rooms", "adults", "children_ages"}
    if not required <= facts.keys() <= required | {"category", "guest_count"}:
        return None
    if (facts.get("category", "Twin") != "Twin" or facts["children_ages"] != "none"
            or type(facts["rooms"]) is not int or facts["rooms"] != 1
            or type(facts["adults"]) is not int or facts["adults"] != 2
            or type(facts.get("guest_count", 2)) is not int or facts.get("guest_count", 2) != 2):
        return None
    try:
        start, end = (date.fromisoformat(facts[key]) for key in ("check_in", "check_out"))
    except (ValueError, TypeError):
        return None
    if (start.isoformat() != facts["check_in"] or end.isoformat() != facts["check_out"]
            or not date(2027, 3, 1) <= start < end <= date(2027, 4, 1)
            or start <= date(2027, 3, 15) < end):
        return None
    description = (f"Twin. Заезд {start:%d.%m.%Y}, выезд {end:%d.%m.%Y}. "
                   "Номеров — 1, взрослых — 2, без детей. За номер за ночь, два взрослых")
    return description, 5000, (end - start).days


def _sport(facts):
    count = facts.get("participants")
    if type(count) is not int or count < 1 or facts.get("service") != "yoga":
        return None
    fields = {"kind", "service", "participants"}
    if (facts.keys() == fields | {"session_id"} and facts["kind"] == "class"
            and facts["session_id"] == "slot-1" and count <= 4):
        return f"Йога. Участников — {count}. Код занятия — slot-1. Одно занятие на участника", 500, count
    if facts.keys() == fields and facts["kind"] == "membership" and count <= 8:
        return f"Абонемент на йогу. Участников — {count}. 8 занятий на участника", 3000, count
    return None


def valid_quote(profile, facts, reply, replacement=False) -> bool:
    """Check the full offer for public March 2027 Twin or yoga fixture facts."""
    if not isinstance(facts, dict) or not isinstance(reply, str) or type(replacement) is not bool:
        return False
    tariff = _hotel(facts) if profile == "hotel" else _sport(facts) if profile == "sport" else None
    if tariff is None:
        return False
    description, unit, quantity = tariff
    price = f" — {_kgs(unit)}" if quantity > 1 else ""
    action = ("Если всё верно, отправьте изменения на рассмотрение." if replacement
              else "Если всё подходит, подтвердите отправку заявки.")
    return reply == f"Демо · {description}{price}. Итого {_kgs(unit * quantity)}. {action}"


def _change(patch):
    if set(patch) == {"participants"}:
        return f"Число участников — {patch['participants']}."
    key, = patch
    label = {"check_in": "Заезд", "check_out": "Выезд"}[key]
    return f"{label} — {date.fromisoformat(patch[key]):%d.%m.%Y}."


def visible(case, step) -> bool:
    """Check the whole reply of one stage44 step against a trusted journey44 case."""
    profile, kind, reply = case["profile"], step["step"], step["reply"]
    if profile not in _QUESTIONS or step["mode"] != "auto" or not isinstance(reply, str):
        return False
    if kind == "intake":
        turn = next((t for t in case["turns"] if t["text"] == step["text"]), None)
        if not turn or step["facts"] != turn["facts"]:
            return False
        if turn["missing"]:
            return (step["asked"] in turn["missing"] and step["asked"] not in turn["facts"]
                    and valid_question(profile, step["asked"], reply))
        return not step["asked"] and valid_quote(profile, turn["facts"], reply)
    if kind == "accept":
        service = "бронирования" if profile == "hotel" else "записи"
        return reply == f"Заявка №1 передана на рассмотрение. Подтверждения {service} пока нет."
    if kind == "edit" and not case["new"]:
        return reply == "Запрос не выполнен. Проверьте номер заявки в истории этого чата."
    preview = case["question"] and case["question"]["script"]["intent"] == "estimate"
    if kind == "question" and not preview:
        cost = _kgs(case["unit"] * case["quantity"])
        return reply in (f"Демо. Заявка №1 — {cost}.", f"Демо. В исходной заявке №1 — {cost}.")
    if not case["new"]:
        return False
    if kind == "confirm_intent":
        return valid_quote(profile, case["turns"][-1]["facts"] | case["patch"], reply, replacement=True)
    if kind == "submit":
        return reply == "Изменения отправлены на рассмотрение. Пока действует исходная заявка."
    change = _change(case["patch"])
    if kind == "edit":
        question = ("Подготовить новый расчёт для заявки №1?" if preview
                    else "Пересчитать стоимость по заявке №1?")
        return reply == f"{change} {question}"
    if kind == "question":
        total = _kgs(case["unit"] * case["new"])
        delta = case["unit"] * (case["new"] - case["quantity"])
        gap = _kgs(abs(delta))
        sign, direction = ("+", "больше") if delta > 0 else ("−", "меньше")
        suffix = " В этом варианте " + change.lower()
        return reply in (
            f"Демо. Предварительно — {total} ({sign}{gap} к №1)." + suffix,
            f"Демо. Предварительно выходит {total}. Это на {gap} {direction}, чем в заявке №1." + suffix,
        )
    return False
