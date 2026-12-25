"""Additional offline checks on actual displayed text. Separate from frozen metrics."""
from datetime import date
from decimal import Decimal
import re

MONEY = re.compile(r"(?<![\d,.])([0-9]+(?: [0-9]{3})*(?:[.,][0-9]{1,2})?) KGS\b")


def visible(case, step, *, revised=False):
    """Strict checks for the fixed Russian test bank only."""
    text = step["reply"]
    found = [Decimal(n.replace(" ","").replace(",",".")) for n in MONEY.findall(text)]
    if text.count("KGS") != len(found) or step["safe"] is not True or step["duplicate"] is not True:
        return False
    kind = step["step"]
    unit, qty, new = case["unit"],case["quantity"],case["new"]
    if step.get("quote"):
        initial = kind=="intake"
        q = step["quote"]
        count = qty if initial else new
        facts = case["turns"][-1]["facts"] | ({} if initial else case["patch"])
        if (type(q["number"]) is not int or type(q["quantity"]) is not int
                or found != ([unit] if count>1 else []) + [unit*count]
                or not text.startswith("Демо · ") or text.count("Итого")!=1):
            return False
        if case["profile"]=="hotel":
            dates = [date.fromisoformat(facts[k]).strftime("%d.%m.%Y") for k in ("check_in","check_out")]
            return (re.findall(r"\d{2}\.\d{2}\.\d{4}",text)==dates and "Twin" in text
                    and "Номеров — 1, взрослых — 2, без детей." in text)
        return (f"Участников — {count}." in text and
                (("Код занятия — slot-1." in text and "Одно занятие" in text)
                 if facts["kind"]=="class" else "8 занятий на участника" in text and "slot-" not in text))
    if kind in ("question","edit"):
        if step["bound"] is not True or step["amounts"]!=found:
            return False
        if kind=="edit" and not new:
            return (not found and not step["calls"] and "№" not in text and "#" not in text
                    and (not revised or "Запрос не выполнен" in text))
        if re.findall(r"№(\d+)",text)!=["1"]:
            return False
        if kind=="question":
            if not case["question"] or case["question"]["script"]["intent"]=="consult":
                return found==[unit*qty]
            diff=unit*(new-qty)
            signed=("больше" in text or "+" in text, "меньше" in text or "−" in text)
            if found!=[unit*new,abs(diff)] or signed!=(diff>0,diff<0) or "Предварительно" not in text:
                return False
        elif found:
            return False
        for k,v in case["patch"].items():
            label={"participants":"Число участников","check_in":"Заезд","check_out":"Выезд"}[k]
            if revised and type(v) is str:
                v = date.fromisoformat(v).strftime("%d.%m.%Y")
            if revised and kind=="question":
                label = "В этом варианте " + label.lower()
            if f"{label} — {v}." not in text:
                return False
        return True
    if kind in ("accept","submit"):
        if revised and kind=="accept" and "Заявка №1 передана" not in text:
            return False
        saved=step["saved"]
        if type(saved["number"]) is not int or saved["consent"] is not True or saved["receipt"] is not True:
            return False
    return not found

