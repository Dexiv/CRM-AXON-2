"""Render source-backed session prices without selecting or reserving a slot."""
from ..core.reply_style import amount
from .hotel_voice import published


def preview(rows, currency, *, implicit, solo, language="ru", catalog=None, price_only=False):
    ask_code = len(rows) > 1 or not implicit
    lines = []
    for slot, key, item in rows:
        copy = (catalog or {}).get(key, {}).get("translations", {}).get(language)
        name = (copy or item)["label"].removeprefix("Демо · ").removeprefix("Demo · ")
        if ask_code:
            name += f" ({slot})"
        scope = "" if solo else {"ru": " за всю группу", "en": " for the whole group",
                                 "ky": " бүт топ үчүн"}[language]
        lines.append(f"{name} — {amount(item['total'], currency)}{scope}.")
    if not price_only:
        question = ({"ru": "Чтобы выбрать занятие, пришлите код в скобках.",
                     "en": "To choose a class, send the code shown in brackets.",
                     "ky": "Сабакты тандоо үчүн кашаадагы кодду жибериңиз."} if ask_code else
                    {"ru": "Вам подходит это занятие?", "en": "Would this class work for you?",
                     "ky": "Бул сабак сизге ылайыктуубу?"})
        lines.append(question[language])
    return ("Demo · " if language == "en" else "Демо · ") + " ".join(lines)


def quote(offer, language, *, active, displayed_choice, estimate_only, replacement):
    calc = offer.evidence["calculation"]
    n = calc["quantity"]
    scope = {"ru": f"Участников — {n}.", "en": f"Participants — {n}.", "ky": f"Катышуучулар — {n}."}[language]
    if calc["session"] and not displayed_choice:
        scope += {"ru": " Код занятия", "en": " Class code", "ky": " Сабактын коду"}[language]
        scope += f" — {calc['session']}."
    label, details = published(offer.evidence, active, language)
    if offer.evidence["source"] == "fixture":
        prefix = "Demo · " if language == "en" else "Демо · "
        label = prefix + label.removeprefix("Демо · ").removeprefix(prefix)
    details = details.rstrip(".")
    if n > 1:
        details += " — " + amount(calc["amount"], offer.currency)
    total = amount(offer.total, offer.currency)
    summary = {"ru": f"Итого {total}.", "en": f"Total — {total}.", "ky": f"Жалпы баасы — {total}."}[language]
    if estimate_only:
        action = {"ru": "Это предварительный расчёт.", "en": "This is an estimate.",
                  "ky": "Бул алдын ала эсеп."}
    elif replacement:
        action = {"ru": "Если всё верно, отправьте изменения на рассмотрение.",
                  "en": "If everything looks right, submit the changes for review.",
                  "ky": "Баары туура болсо, өзгөртүүлөрдү кароого жөнөтүңүз."}
    else:
        action = {"ru": "Если всё подходит, подтвердите отправку заявки.",
                  "en": "If that works for you, confirm that you’d like to send the request.",
                  "ky": "Баары туура келсе, өтүнмөнү жөнөтүүнү ырастаңыз."}
    return f"{label}. {scope} {details}. {summary} {action[language]}"
