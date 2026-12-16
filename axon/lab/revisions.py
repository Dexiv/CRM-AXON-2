"""Handle explicit corrections only when both sides bind to one known field."""
import re

from .language import _NUMBER, _WORDS, extract, matches_count_form

# A correction is a complete utterance. A number without a unit on the left may
# refer to the same unit on the right, never the other way around.
_CONTRAST = re.compile(r"(?:нас\s+)?не\s+([^,;!?]{1,72}?)\s*,?\s+а\s+([^,;!?]{1,72})", re.I)
_REPLACE = re.compile(r"вместо\s+([^,;!?]{1,72}?)\s+(?:хочу|нужно|нужна|давайте)\s+([^,;!?]{1,72})", re.I)
_CHANGE = re.compile(
    r"\b(?:не|или|либо|вместо|измен\w*|поменя\w*|перенес\w*|друг\w*|исправ\w*|отмен\w*|"
    r"передум\w*|теперь|замени\w*|поправ\w*|уже|иначе|ошиб\w*|actually|instead|change|not)\b", re.I)
_GROUP = re.compile(
    rf"\b(?:(?:нас|будем|приедем|на|для|группа|едет|будет|едут)\s+{_NUMBER}|"
    rf"{_NUMBER}\s+(?:человек\w*|гост\w*|люд\w*)|вдво[её]м|втро[её]м|вчетвером)\b", re.I)
_TIME = re.compile(r"\b(?:\d{1,2}[:.]\d{2}|\d{1,2}\s+(?:утра|дня|вечера|ночи)|врем\w*|час\w*)\b", re.I)


def change_hint(text, lexicon, facts):
    if _CHANGE.search(text) or _GROUP.search(text) or _TIME.search(text):
        return True
    # An unparsed value attached to an existing field can supersede that field.
    # Never reuse it merely because the new number or qualifier was malformed.
    for key, terms in lexicon.get("fields", {}).items():
        if key not in facts:
            continue
        words = [*terms.get("units", ()), *terms.get("prefixes", ()), *terms.get("aliases", ())]
        if any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", text, re.I) for w in words if len(w) >= 3):
            return True
    return False


def possible_replacement(text, lexicon):
    """Avoid selecting a default for an unresolved optional choice."""
    return bool(lexicon.get("selection") and (
        re.search(r"\b(?:нуж\w*|хочу|хотим|ищ\w*|категори\w*|выбира\w*|хотел\w*)\b", text, re.I)
        or re.fullmatch(r"\s*[^\W\d_]+(?:\s+[^\W\d_]+){0,2}\s*", text)
        and not re.fullmatch(r"\s*(?:спасибо|привет|здравствуйте|добрый день|добрый вечер)\s*", text, re.I)))


def correction(text, fields, lexicon, facts):
    if not facts or not lexicon or len(text) > 170:
        return None
    sentence = text.strip(" .!")
    pair = _CONTRAST.fullmatch(sentence) or _REPLACE.fullmatch(sentence)
    if not pair:
        return None
    vocab = {**lexicon, "partial_dates": False, "fillers": []}
    old, new = pair[1].strip(), pair[2].strip()
    newer = extract(new, fields, vocab, None)
    if len(newer) != 1:
        return None
    entry, = newer
    key = entry["field"]
    spec = next(s for s in fields if s["id"] == key)
    if key not in facts or spec["type"] not in ("number", "choice") or facts[key] == entry["value"]:
        return None
    prior = extract(old, fields, vocab, None)
    if not prior and spec["type"] == "number" and re.fullmatch(_NUMBER, old, re.I):
        if not matches_count_form(old, vocab["fields"][key]):
            return None
        old_value = int(old) if old.isascii() and old.isdigit() else _WORDS.get(old.casefold())
    elif len(prior) == 1 and prior[0]["field"] == key:
        old_value = prior[0]["value"]
    else:
        return None
    if old_value != facts[key]:
        return None
    offset = text.index(sentence) + pair.start(2)
    return key, entry["value"], tuple(offset + n for n in entry["span"])

