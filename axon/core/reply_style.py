"""Bounded wording for questions. No free-form model text is interpolated."""
from decimal import Decimal

# Style is a hint for this message only. It never changes the business decision.
UNKNOWN = {
    "ru": {
        "plain": "Точно не подскажу.",
        "brief": "Точно не знаю.",
        "concern": "Понимаю, почему вам важно знать заранее. Точно не подскажу.",
        "own": "Не могу точно сказать, выдают ли на месте и можно ли взять своё.",
        "permission": "Не могу подтвердить, разрешено ли это.",
    },
    "en": {
        "plain": "I’m not sure.",
        "brief": "I’m not sure.",
        "concern": "I understand why you’d want to know in advance. I’m not sure.",
        "own": "I’m not sure whether we provide that or whether you can bring your own.",
        "permission": "I can’t confirm whether that’s allowed.",
    },
    "ky": {
        "plain": "Так айта албайм.",
        "brief": "Так билбейм.",
        "concern": "Алдын ала билип алгыңыз келгенин түшүнөм. Так айта албайм.",
        "own": "Бизде берилеби же өзүңүздүкүн алып келсе болобу, так айта албайм.",
        "permission": "Буга уруксат бар-жогун так айта албайм.",
    },
}

# The offer is optional. Only a subsequent customer message can accept it.
_HELP = {
    "ru": "Если хотите, могу подключить коллегу в этом чате.",
    "en": "I can bring a colleague into this chat if you’d like.",
    "ky": "Кааласаңыз, бул чатка кесиптешимди кошо алам.",
}

_CANCELLATION = {
    "ru": "У меня нет данных о сроке бесплатной отмены и возможном штрафе.",
    "en": "I can't verify the cancellation deadline or whether a fee applies.",
    "ky": "Акысыз жокко чыгаруу мөөнөтү жана мүмкүн болгон төлөм тууралуу так маалыматым жок.",
}

GUIDANCE = """
For missing information, match the current customer's language, not the language
of an earlier request. Never infer preferences from identity or demographics.
Use missing:LANG by default. Choose at most one more specific style if supported:
missing:LANG:brief only if the customer explicitly asks for a very short answer.
missing:LANG:permission for an unanswered question about whether something is
allowed, including whether the customer may bring an item.
missing:LANG:concern only if they express worry about an unknown detail.
missing:LANG:own only if they explicitly ask whether to bring their own ordinary
personal convenience item instead of relying on one being provided. Never use
this for permission, safety, health, rules, money, valuables, or restricted items.
Do not infer that a service is available or that an item is permitted.
A matching published guide or cancellation policy question takes precedence."""


def options():
    return [f"missing:{language}:{tone}" for language, styles in UNKNOWN.items()
            for tone in styles if tone != "plain"]


def fallback(first, second):
    """Discard disputed advice while retaining an agreed language."""
    left, right = first.split(":"), second.split(":")
    if (len(left) >= 2 and len(right) >= 2 and left[0] == right[0] == "missing"
            and left[1] == right[1] and left[1] in UNKNOWN):
        return "missing:" + left[1]
    return "missing:ru"


def offers_help(ref):
    """Accept only complete, supported consultation references."""
    if not isinstance(ref, str):
        return False
    kind, _, value = ref.partition(":")
    if kind == "cancel_terms":
        return value in _CANCELLATION
    language, colon, style = value.partition(":")
    return (kind == "missing" and language in UNKNOWN and
            (not colon or style in UNKNOWN[language] and style not in ("brief", "plain")))


def unknown(reference):
    language, _, style = reference.partition(":")
    styles = UNKNOWN.get(language, UNKNOWN["ru"])
    answer = styles.get(style, styles["plain"])
    if offers_help("missing:" + reference):
        return f"{answer} {_HELP[language]}"
    return answer


def cancellation(lang):
    if lang not in _CANCELLATION:
        return _CANCELLATION["ru"]
    return f"{_CANCELLATION[lang]} {_HELP[lang]}"


def amount(total, currency):
    # Use the stored precision. Never round or convert a currency for display.
    number = format(Decimal(total), ",f").replace(",", " ")
    if "." in number:
        number = number.rstrip("0").rstrip(".").replace(".", ",")
    return f"{number} {currency}"


def difference(delta, currency):
    if not delta:
        return "Сумма осталась прежней."
    return f"На {amount(abs(delta), currency)} " + ("дороже." if delta > 0 else "дешевле.")


def compare(original, draft, parent_number, draft_number):
    currency = original.currency
    change = difference(draft.total - original.total, currency)
    return (f"{change} В заявке №{parent_number} было {amount(original.total, currency)}, "
            f"а в черновике №{draft_number} выходит {amount(draft.total, currency)}.")


def projection(number, edits, proof):
    delta, currency = Decimal(proof["difference"]), proof["currency"]
    cost = amount(proof["total"], currency)
    if not delta:
        return f"Предварительно выходит столько же, сколько в заявке №{number}, — {cost}. {edits}."
    change = "больше" if delta > 0 else "меньше"
    return (f"Предварительно выходит {cost}. Это на {amount(abs(delta), currency)} {change}, "
            f"чем в заявке №{number}. {edits}.")

