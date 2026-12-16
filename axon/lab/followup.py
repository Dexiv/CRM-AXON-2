"""Bind a short literal to a real question, or verify both sides of a correction.

The caller supplies only public fields and the question from the current
conversation. Missing fields and the order of a form are never evidence.
"""
import re

from .assistant import _AMBIGUOUS, _public, staff_reason
from .language import _WORDS, per_unit
from ..core.process import valid


_LEAD = re.compile(r"(?:(?:давайте\s+)?(?:вс[её][- ]таки|вс[её] же|тогда|лучше)|давайте)\s+", re.I)
_PEOPLE = re.compile(r"нас\s+(?:будет\s+)?(?P<value>\w+)", re.I)
_CONTRAST = re.compile(r"не\s+(?P<old>[^,]+?)\s*(?:,\s*|\s+)а\s+(?P<new>[^,]+)", re.I)
_SWITCH = re.compile(r"(?P<old>.+?)\s+(?:на|→|->)\s+(?P<new>.+)", re.I)
_INSTEAD = re.compile(r"(?P<new>.+?)\s+вместо\s+(?P<old>.+)", re.I)
_REPLACE = re.compile(r"вместо\s+(?P<old>.+?)(?:\s*[,–—]\s*|\s+)(?P<new>.+)", re.I)
_BOOLEAN = {"да", "нет", "true", "false", "yes", "no"}
_NUMBERS = {**_WORDS, "одно": 1}
_FORMS = {
    "masculine": {"один", "два"},
    "feminine": {"одна", "одну", "две"},
    "neuter": {"одно", "два"},
    "person": {"один", "одна", "одного", "одну", "два", "две", "двое", "двоих",
               "трое", "троих", "четверо", "четверых", "пятеро", "пятерых", "шестеро",
               "семеро", "восьмеро"},
}
_MARKED = set.union(*_FORMS.values())


def _amount(word, spec, terms):
    if spec["type"] != "number":
        return None
    if re.fullmatch(r"0|[1-9][0-9]{0,8}", word):
        value = int(word)
    else:
        form = terms.get("count_form")
        if word in _MARKED and word not in _FORMS.get(form, ()):
            return None
        value = _NUMBERS.get(word)
    return value if value is not None and valid(spec, value) else None


def _choice(word, specs, vocabulary):
    # Match across all public options first. A collision must not be resolved
    # by field iteration order or by the value we happen to have stored.
    if (_AMBIGUOUS.search(word) or word in _BOOLEAN or word in _NUMBERS
            or re.search(r"\d|\b(?:ли|можно|пожалуй|наверное)\b", word)):
        return None
    found = set()
    for key, spec in specs.items():
        if spec["type"] != "choice":
            continue
        aliases = vocabulary.get(key, {}).get("aliases", {})
        choices = [(value, value) for value in spec["values"]] + list(aliases.items())
        for phrase, value in choices:
            if " ".join(phrase.casefold().split()) == word and valid(spec, value):
                found.add((key, value))
    return next(iter(found)) if len(found) == 1 else None


def parse(text, fields, lexicon, facts, asked):
    """Return one validated update and its exact Python string offsets, or abstain."""
    if (type(text) is not str or not 0 < len(text) <= 180
            or re.search(r"[?;:=\n\r]", text) or staff_reason(text) or per_unit(text, lexicon)):
        return None
    vocabulary = (lexicon or {}).get("fields", {})
    headcount = (lexicon or {}).get("headcount")
    specs = {f["id"]: f for f in fields if f["type"] in ("number", "choice")
             and not f.get("private") and _public({"title": "", **f}, set())}
    target = asked[0] if isinstance(asked, (list, tuple)) and len(asked) == 1 else None
    start = len(text) - len(text.lstrip())
    body = text.strip()
    if body.endswith((".", "!")):
        body = body[:-1].rstrip()
    lead = _LEAD.match(body)
    if lead:
        start += lead.end()
        body = body[lead.end():]
    if not body:
        return None

    def result(key, value, offset, size):
        return {"patch": {key: value}, "spans": {key: [start + offset, start + offset + size]}, "dates": None}

    pair = (_CONTRAST.fullmatch(body) or _SWITCH.fullmatch(body)
            or _INSTEAD.fullmatch(body) or _REPLACE.fullmatch(body))
    if pair:
        old, new = (" ".join(pair[k].casefold().split()) for k in ("old", "new"))
        prior, replacement = (_choice(word, specs, vocabulary) for word in (old, new))
        if prior and replacement and prior[0] == replacement[0]:
            key, previous = prior
            value = replacement[1]
        elif pair.re is _CONTRAST and target in specs and not prior and not replacement:
            key = target
            previous, value = (_amount(w, specs[key], vocabulary.get(key, {})) for w in (old, new))
        else:
            return None
        if (previous is None or value is None or previous == value
                or type(facts.get(key)) is not type(previous) or facts[key] != previous):
            return None
        return result(key, value, pair.start("new"), len(pair["new"]))

    people = _PEOPLE.fullmatch(body)
    if people:
        # A total cannot be assigned to one subgroup, even when it is the
        # only unanswered field. Only an explicit total-count role can bind it.
        if headcount not in specs or vocabulary.get(headcount, {}).get("count_form") != "person":
            return None
        value = _amount(people["value"].casefold(), specs[headcount], vocabulary[headcount])
        return result(headcount, value, people.start("value"), len(people["value"])) if value is not None else None

    word = " ".join(body.casefold().split())
    choice = _choice(word, specs, vocabulary)
    if choice:
        key, value = choice
        if key == target or (lead and key in facts and facts[key] != value):
            return result(key, value, 0, len(body))
        return None
    if target not in specs:
        return None
    # Pronounced collective corrections can refer to the entire party.
    # A plain literal answer to a single explicit question is less ambiguous.
    if (lead and word in _FORMS["person"] and target != headcount
            and vocabulary.get(target, {}).get("count_form") == "person"):
        return None
    value = _amount(word, specs[target], vocabulary.get(target, {}))
    return result(target, value, 0, len(body)) if value is not None else None
