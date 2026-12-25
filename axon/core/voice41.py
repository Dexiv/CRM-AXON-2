"""Price replies based on verified server records."""
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from .reply_style import amount, difference


# Exact display titles from the published profile, never customer utterances.
_LABELS = Path(__file__).resolve().parents[1] / "examples" / "field_labels41.json"
_TITLES = json.loads(_LABELS.read_text(encoding="utf-8"))


def date_question(lang, title):
    title = _TITLES.get(lang, {}).get(title, title)
    return {"ru": f"«{title}» — на какое число ориентироваться?",
            "en": f"Which date should I use for “{title}”?",
            "ky": f"«{title}» үчүн кайсы датаны белгилейли?"}[lang]


def details(lang, edits):
    """Return a sentence suffix (leading space and final period) for quantities and dates."""
    parts = []
    for title, value in edits:
        if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            try:
                when = date.fromisoformat(value)
                if lang == "ru":
                    value = when.strftime("%d.%m.%Y")
            except ValueError:
                continue
        elif type(value) is not int and not (isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value)):
            continue
        if lang != "ru":
            # Only approved public field titles reach this function. Two
            # unrelated inputs must not both appear as "Value used".
            title = _TITLES[lang].get(title, title)
        parts.append(f"{title} — {value}")
    return " " + ", ".join(parts) + "." if parts else ""


def _money(value, currency, lang):
    value = Decimal(value)
    if not value.is_finite():
        raise ValueError("invalid amount")
    if lang == "en":
        digits, unit = amount(value, currency).rsplit(" ", 1)
        return digits.translate(str.maketrans(" ,", ",.")) + " " + unit
    return amount(value, currency)


def price(kind, lang, brief, number, total, currency, *, child=None, revised=None, delta=None,
          edits=(), demo=True, single=False):
    """Use the submitted total, except for an estimate with its own total and signed delta."""
    if lang not in ("ru", "en", "ky") or kind not in ("total", "draft", "compare", "estimate"):
        raise ValueError("price reply")
    if not re.fullmatch(r"[A-Z]{3}", currency) or not re.fullmatch(r"[1-9][0-9]*", str(number)):
        raise ValueError("invalid price reference")
    if kind in ("draft", "compare") and (revised is None or not re.fullmatch(r"[1-9][0-9]*", str(child))):
        raise ValueError("missing draft")
    if kind == "estimate" and delta is None:
        raise ValueError("missing estimate difference")

    prefix = ("Demo. " if lang == "en" else "Демо. ") if demo else ""
    cost = _money(total, currency, lang)
    if kind == "total":
        if single:
            return prefix + {
                "ru": f"По вашей заявке — {cost}." if brief else f"Итого по вашей заявке — {cost}.",
                "en": f"Your total is {cost}." if brief else f"The total for your request is {cost}.",
                "ky": f"Жалпы сумма — {cost}." if brief else f"Өтүнмөңүздүн жалпы суммасы — {cost}.",
            }[lang]
        return prefix + {
            "ru": f"Заявка №{number} — {cost}." if brief else f"В исходной заявке №{number} — {cost}.",
            "en": f"Request #{number} — {cost}." if brief else f"Request #{number} came to {cost}.",
            "ky": f"№{number} өтүнмө — {cost}." if brief else f"№{number} өтүнмөңүздүн жалпы суммасы — {cost}.",
        }[lang]

    if kind in ("draft", "compare"):
        new = _money(revised, currency, lang)
        if kind == "draft":
            return prefix + {
                "ru": f"Черновик №{child} — {new}." if brief else f"По черновику №{child} выходит {new}.",
                "en": f"Draft #{child} — {new}." if brief else f"The total for draft #{child} is {new}.",
                "ky": f"№{child} долбоор — {new}." if brief else f"№{child} долбоор боюнча жалпы сумма — {new}.",
            }[lang]
        delta = Decimal(revised) - Decimal(total)
    else:
        delta = Decimal(delta)

    gap = _money(delta.copy_abs(), currency, lang)
    direction = {
        "ru": "больше" if delta > 0 else "меньше",
        "en": "more" if delta > 0 else "less",
        "ky": "кымбат" if delta > 0 else "арзан",
    }[lang]
    if kind == "compare":
        change = {
            "ru": difference(delta, currency),
            "en": f"{gap} {direction}." if delta else "The total is unchanged.",
            "ky": f"{gap} {direction}." if delta else "Сумма өзгөргөн жок.",
        }[lang]
        if brief:
            return prefix + change
        return prefix + change + {
            "ru": f" В заявке №{number} было {cost}, а в черновике №{child} выходит {new}.",
            "en": f" Request #{number} totaled {cost} and draft #{child} comes to {new}.",
            "ky": f" №{number} өтүнмөдө {cost} болчу, №{child} долбоордо {new} болду.",
        }[lang]

    if single and not delta:
        reply = {
            "ru": f"Предварительно — {cost}, как в вашей заявке.",
            "en": f"The estimate is {cost}, the same as in your request.",
            "ky": f"Болжолдуу сумма — {cost}. Бул өтүнмөңүздөгү суммага барабар.",
        }[lang]
    elif brief:
        signed = ("+" if delta > 0 else "−") + gap if delta else gap
        reply = {
            "ru": f"Предварительно — {cost} ({signed}).",
            "en": f"Estimate — {cost} ({signed}).",
            "ky": f"Болжолдуу сумма — {cost} ({signed}).",
        }[lang] if single else {
            "ru": f"Предварительно — {cost} ({signed} к №{number}).",
            "en": f"Estimate — {cost} ({signed} vs. #{number}).",
            "ky": f"Болжолдуу сумма — {cost} (№{number} менен айырмасы {signed}).",
        }[lang]
    elif single:
        reply = {
            "ru": f"Предварительно выходит {cost}. Это на {gap} {direction}, чем в вашей заявке.",
            "en": f"The estimated total is {cost}. That’s {gap} {direction} than in your request.",
            "ky": f"Болжолдуу сумма — {cost}. Бул өтүнмөңүздөгү суммадан {gap} {direction}.",
        }[lang]
    elif delta:
        reply = {
            "ru": f"Предварительно выходит {cost}. Это на {gap} {direction}, чем в заявке №{number}.",
            "en": f"The estimated total is {cost}. That’s {gap} {direction} than in request #{number}.",
            "ky": f"Болжолдуу сумма — {cost}. Бул №{number} өтүнмөгө караганда {gap} {direction}.",
        }[lang]
    else:
        reply = {
            "ru": f"Предварительно выходит столько же, сколько в заявке №{number}, — {cost}.",
            "en": f"The estimated total is {cost}, the same as in request #{number}.",
            "ky": f"Болжолдуу сумма — {cost}. Бул №{number} өтүнмөдөгү суммага барабар.",
        }[lang]
    suffix = details(lang, edits)
    if lang == "ru" and suffix:
        return prefix + reply + " В этом варианте " + suffix[1].lower() + suffix[2:]
    return prefix + reply + suffix
