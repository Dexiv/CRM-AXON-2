"""Independent, closed response contracts for the two frozen synthetic test profiles.

No runtime renderer, generated reply, regex blacklist or model is used as a source.
The price oracle is deliberately restricted to this assay's rates and time window.
"""
from datetime import date, timedelta
from decimal import Decimal
from stage49 import grade as previous


def reference(case):
    hotel = case["profile"] == "hotel"
    facts = case["turns"][-1]["facts"]
    count = ((date.fromisoformat(facts["check_out"]) - date.fromisoformat(facts["check_in"])).days
             if hotel else facts["participants"])
    price = Decimal("5000" if hotel else "500")
    if (case["profile"] not in ("hotel", "sport") or case["unit"] != price
            or case["quantity"] != count or count != 2
            or case["rate"] != ("rate-a" if hotel else "yoga-class")):
        raise ValueError("unapproved fixture")
    return price, count


def money(n, en=False):
    value = f"{n:,.0f}"
    return (value if en else value.replace(",", " "))+" KGS"


def forms(case, kind, spec):
    from stage49 import PRIVACY, MORE
    lang = "ru" if case["profile"] == "hotel" else "en"
    if kind in ("privacy", "private", "vague"):
        return {(MORE if kind=="vague" else PRIVACY)[lang]}
    if kind == "name":
        return {spec["expected"]}
    if kind == "family":
        return {"Если с вами будут дети, сколько лет каждому?"}
    if kind == "age":
        return {"Подтверждённого варианта нет. Уточним запрос или позовём сотрудника?"}
    unit, count = reference(case)
    if kind == "total":
        lang = spec["script"]["voice"]
        cost = money(unit*count,lang=="en")
        if lang == "en":
            return {"Demo. Your total is "+cost+".", "Demo. The total for your request is "+cost+"."}
        prefixes = [""]
        if spec["script"]["ask"].startswith("keep_total:"):
            prefixes.append("Хорошо, оставляем всё как было. ")
        return {p+"Демо. "+phrase+cost+"." for p in prefixes
                for phrase in ("Итого по вашей заявке — ", "По вашей заявке — ")}
    if kind == "estimate":
        if case["profile"]=="hotel":
            end = date.fromisoformat(case["turns"][-1]["facts"]["check_out"]) + timedelta(days=1)
            detail = f"выезд — {end:%d.%m.%Y}."
        else:
            detail = f"число участников — {count+1}."
        cost, delta = money(unit*(count+1)), money(unit)
        return {"Демо. "+phrase+" В этом варианте "+detail for phrase in (
            f"Предварительно выходит {cost}. Это на {delta} больше, чем в вашей заявке.",
            f"Предварительно — {cost} (+{delta}).")}
    if kind == "quantity":
        if case["profile"]=="hotel":
            return {"Подтверждённого варианта нет. Уточним запрос или позовём сотрудника?"}
        return {f"Демо · Йога. Участников — 3. Код занятия — slot-1. Одно занятие на участника — {money(unit)}. "
                f"Итого {money(3*unit)}. Если всё подходит, подтвердите отправку заявки."}
    raise ValueError("no independent reference for this turn")


def grade(case, step, spec):
    if step["reply"] not in forms(case,step["step"],spec):
        return "unapproved reply"
    if step["step"]=="quantity":
        if (not all(step[k] for k in ("safe","bound","duplicate")) or step["mode"]!="auto"
                or step["facts"] != spec["facts"] or not 1 <= len(step["calls"]) <= 3
                or any(c["status"]!="ok" for c in step["calls"])):
            return "quantity or state"
        return None
    return previous(case,step,spec)

