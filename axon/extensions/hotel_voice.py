"""Stay quote presentation. Published copy has no authority over pricing or consent."""
from datetime import date

from ..core.reply_style import amount


def room_limit(language, *, partial=False):
    notice, single = {
        "ru": ("Здесь я могу рассчитать только один номер. Чтобы проверить несколько, попросите меня подключить менеджера.",
               "Если планируете один номер, уточните детали."),
        "en": ("I can only quote one room here. For multiple rooms, ask me to connect you with a manager.",
               "If you need just one room, please share a few details."),
        "ky": ("Бул жерде бир бөлмөнүн гана баасын эсептей алам. Бир нече бөлмө үчүн менден менеджерди чакырууну сураныңыз.",
               "Бир бөлмө керек болсо, маалыматты тактап коюңуз."),
    }[language]
    return f"{notice} {single}" if partial else notice


def stay_unavailable(facts, language):
    start, end = (date.fromisoformat(facts[k]).strftime("%d.%m.%Y") for k in ("check_in", "check_out"))
    return {
        "ru": f"Демо · С {start} по {end} нет доступных вариантов по вашему запросу. Проверить другие даты?",
        "en": f"Demo · No matching rooms are available from {start} to {end}. Shall I check other dates?",
        "ky": f"Демо · {start}–{end} аралыгында сизге ылайыктуу бош бөлмө жок. Башка күндөрдү текшерейинби?",
    }[language]


def stay_scope(calc, language="ru"):
    """Describe only the occupants used in the verified calculation."""
    rooms, adults = calc["rooms"], calc["adults"]
    ages = [] if calc["children_ages"] == "none" else calc["children_ages"].split(",")
    if language == "en":
        scope = f"{rooms} room{'s' if rooms != 1 else ''}, {adults} adult{'s' if adults != 1 else ''}"
        if not ages:
            return scope + ", no children."
        if len(ages) == 1:
            return scope + f" and one child (age {ages[0]})."
        return scope + f" and {len(ages)} children (ages {', '.join(ages)})."
    if language == "ky":
        scope = f"{rooms} бөлмө, {adults} чоң киши"
        if not ages:
            return scope + ", балдар жок."
        if len(ages) == 1:
            return scope + f" жана {ages[0]} жаштагы бир бала."
        return scope + f" жана {len(ages)} бала. Балдардын жашы — {', '.join(ages)}."
    scope = f"Номеров — {rooms}, взрослых — {adults}"
    if not ages:
        return scope + ", без детей."
    if len(ages) == 1:
        age = int(ages[0])
        unit = "год" if age == 1 else "года" if 2 <= age <= 4 else "лет"
        return scope + f", один ребёнок ({age} {unit})."
    return scope + f", детей — {len(ages)}. Возраст детей (лет) — {', '.join(ages)}."


def published(evidence, active, language):
    """Do not mix a stale offer with a later translation or partial package terms."""
    item = evidence["item"]
    original = item["label"], item["terms"]
    if (language == "ru" or active is None or evidence.get("version") != str(active.pk)
            or evidence.get("digest") != active.digest):
        return original
    row = active.config["catalog"].get(evidence["rate_id"])
    localized = row and row.get("translations", {}).get(language)
    if not localized:
        return original
    terms = localized["terms"]
    if "package_terms" in row:
        detail = localized.get("package_terms", {}).get(str(evidence["calculation"]["nights"]))
        if not detail:
            return original
        terms += " " + detail
    return localized["label"], terms


def quote_text(offer, language="ru", *, active=None, replacement=False, estimate_only=False):
    """Localize a verified stay without changing its evidence or proposing a new action."""
    calc = offer.evidence["calculation"]
    if calc["unit"] not in ("night", "package"):
        raise ValueError("unknown_quote_unit")
    lang = language if language in ("en", "ky") else "ru"
    label, terms = published(offer.evidence, active, lang)
    if offer.evidence["source"] == "fixture":
        prefix = "Demo · " if lang == "en" else "Демо · "
        label = prefix + label.removeprefix("Демо · ").removeprefix(prefix)
    arrival, departure = (date.fromisoformat(calc[k]).strftime("%d.%m.%Y") for k in ("check_in", "check_out"))
    dates = {"ru": f"Заезд {arrival}, выезд {departure}.",
             "en": f"Check-in {arrival}, check-out {departure}.",
             "ky": f"Кирүү күнү — {arrival}, чыгуу күнү — {departure}."}[lang]
    detail = terms.rstrip(".")
    if calc["quantity"] > 1:
        detail += " — " + amount(calc["amount"], offer.currency)
    total = amount(offer.total, offer.currency)
    summary = {"ru": f"Итого {total}.", "en": f"Total for the stay — {total}.",
               "ky": f"Жалпы баасы — {total}."}[lang]
    if estimate_only:
        action = {"ru": "Это предварительный расчёт.", "en": "This is an estimate.",
                  "ky": "Бул алдын ала эсеп."}[lang]
    elif replacement:
        action = {"ru": "Если всё верно, отправьте изменения на рассмотрение.",
                  "en": "If everything looks right, submit the changes for review.",
                  "ky": "Баары туура болсо, өзгөртүүлөрдү кароого жөнөтүңүз."}[lang]
    else:
        action = {"ru": "Если всё подходит, подтвердите отправку заявки.",
                  "en": "If that works for you, confirm that you’d like to send the request.",
                  "ky": "Баары туура келсе, өтүнмөнү жөнөтүүнү ырастаңыз."}[lang]
    return f"{label}. {dates} {stay_scope(calc, lang)} {detail}. {summary} {action}"


def preview_text(calculation, cost, terms, language):
    """A duration preview does not edit the draft. Show changed terms in full."""
    if calculation["unit"] not in ("night", "package"):
        raise ValueError("unknown_quote_unit")
    start, end = (date.fromisoformat(calculation[k]).strftime("%d.%m.%Y") for k in ("check_in", "check_out"))
    scope = stay_scope(calculation, language)
    if language == "en":
        detail = f" Terms for this stay — {terms.rstrip('.')}." if terms else ""
        return (f"Demo · From {start} to {end}, the total would be {cost}.{detail} "
                f"{scope} Your original dates are unchanged.")
    if language == "ky":
        detail = f" Бул мөөнөттүн шарттары — {terms.rstrip('.')}." if terms else ""
        return (f"Демо · {start}–{end} аралыгында жалпы баасы {cost} болот.{detail} "
                f"{scope} Баштапкы күндөр өзгөргөн жок.")
    detail = f" Условия на этот срок — {terms.rstrip('.')}." if terms else ""
    return (f"Демо · С {start} по {end} получится {cost} за весь период.{detail} "
            f"{scope} Исходные даты сохранил.")
