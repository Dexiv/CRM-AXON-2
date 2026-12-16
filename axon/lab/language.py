"""Parse a complete utterance using literal vocabulary from a trusted profile.

Every change carries offsets into the original string. Unknown words, competing
bindings, repeated fields and invalid values reject the entire interpretation.
"""
from datetime import date
import re

from ..core.process import valid


_COUNT = {
    1: "один одна одного одну one",
    2: "два две двое двух двоих two",
    3: "три трое трех трёх троих three",
    4: "четыре четверо четырех четырёх четверых four",
    5: "пять пятеро пяти пятерых five",
    6: "шесть шестеро шести six", 7: "семь семеро семи seven",
    8: "восемь восьмеро восьми eight", 9: "девять nine", 10: "десять ten",
    11: "одиннадцать eleven", 12: "двенадцать twelve",
}
_WORDS = {word: n for n, words in _COUNT.items() for word in words.split()}
_MONTH = {name: i for names in (
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря",
    "january february march april may june july august september october november december",
) for i, name in enumerate(names.split(), 1)}


def _options(phrases):
    # Profile strings are data, never regular expressions.
    parts = [r"\s+".join(map(re.escape, s.split())) for s in phrases if s.strip()]
    return "(?:" + "|".join(sorted(parts, key=len, reverse=True)) + ")" if parts else "(?!)"


_NUMBER = r"(?:[1-9][0-9]{0,8}|0|" + _options(_WORDS) + ")"
_DATE = (r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}|"
         r"[0-9]{1,2}\s+" + _options(_MONTH) + r"\s+[0-9]{4})")
_PATTERNS = {"number": _NUMBER, "date": _DATE}
_RANGE = rf"({_DATE})(?:\s*[-–—]\s*|\s+(?:по|до|to)\s+)({_DATE})(?!\w)"
_YEARLESS = re.compile(r"([0-9]{1,2})\s+(" + _options(_MONTH) + r")(?!\w)", re.I)
_CLOCK = re.compile(r"(?:в|к)\s+(?:[01]?[0-9]:[0-5][0-9]|2[0-3]:[0-5][0-9]|"
                    r"(?:[1-9]|1[0-2])\s+(?:утра|дня|вечера|ночи))(?!\w)", re.I)


def _day(raw):
    if "-" in raw:
        return date.fromisoformat(raw).isoformat()
    day, month, year = raw.replace(".", " ").casefold().split()
    return date(int(year), int(month) if month.isdigit() else _MONTH[month], int(day)).isoformat()


def _literal(kind, raw):
    if kind == "date":
        return _day(raw)
    if kind == "number":
        return int(raw) if raw.isdigit() else _WORDS[raw.casefold()]
    return raw


def matches_count_form(raw, terms):
    # Collective numerals are not evidence for an inanimate singular unit.
    if terms.get("count_form") not in ("masculine", "neuter", "feminine"):
        return True
    return raw.casefold() not in {"двое", "двоих", "трое", "троих", "четверо", "четверых",
                                  "пятеро", "пятерых", "шестеро", "семеро", "восьмеро"}


def _rules(specs, lexicon):
    for key, terms in lexicon["fields"].items():
        if key not in specs:
            continue
        kind = specs[key]["type"]
        for phrase, value in terms.get("aliases", {}).items():
            if phrase.strip():
                yield key, re.compile(rf"({_options([phrase])})(?!\w)", re.I), value
        if kind == "number" and terms.get("units"):
            units = _options(terms["units"])
            yield key, re.compile(rf"({_NUMBER})\s+{units}(?!\w)", re.I), None
        if terms.get("prefixes") and kind in _PATTERNS:
            labels = _options(terms["prefixes"])
            yield key, re.compile(rf"{labels}(?:\s*[:=]\s*|\s+)({_PATTERNS[kind]})(?!\w)", re.I), None


def per_unit(text, lexicon):
    """A rate or distribution is not a total. Never infer the multiplier."""
    units = [unit for terms in (lexicon or {}).get("fields", {}).values()
             for unit in terms.get("units", ())]
    if not units:
        return False
    unit = _options(units)
    denominator = _options([*units, *lexicon.get("denominators", ())])
    text = re.sub(r"[.,;]+", " ", text)
    return bool(re.search(
        rf"\b(?:по\s+{_NUMBER}\s*{unit}|{unit}\s*(?:/|\b(?:на|за|в|per|for|in)\s+)"
        rf"\s*(?:(?:кажд\w*|один|одного|one|each|every|a)\s+)?{denominator})\b",
        text, re.I))


def extract(text, fields, lexicon, today):
    """Return typed facts or []. Explicit years only, independent of the server clock.

    'today' is intentionally never used to fill missing information. Business
    deadlines and past dates are checked separately after interpretation.
    """
    if not lexicon or not lexicon.get("fields") or not text or len(text) > 8000:
        return []
    if per_unit(text, lexicon):
        return []
    specs = {field["id"]: field for field in fields}
    rules = list(_rules(specs, lexicon))
    pair = lexicon.get("range", ())
    dates = None
    if len(pair) == 2 and all(specs.get(k, {}).get("type") == "date" for k in pair):
        starts = _options(lexicon["fields"].get(pair[0], {}).get("prefixes", ()))
        dates = re.compile(rf"(?:{starts}(?:\s*[:=]\s*|\s+))?" + _RANGE, re.I)
    skip = re.compile(r"\s+|[.!;,](?![0-9])|(?<=[^\W\d_])[,;]|"
                      + _options(lexicon.get("fillers", ())) + r"(?!\w)", re.I)
    result = {}
    partial_day = partial_time = False

    def add(key, value, span):
        if key in result or not valid(specs[key], value):
            raise ValueError("conflicting or invalid evidence")
        result[key] = {"field": key, "value": value, "span": list(span)}

    position = 0
    try:
        while position < len(text):
            if lexicon.get("partial_dates"):
                # Treat at most one yearless day and one time as unresolved.
                # None of these digits is evidence of a quantity or identifier.
                if match := _YEARLESS.match(text, position):
                    month = _MONTH[match[2].casefold()]
                    days = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
                    if partial_day or not 1 <= int(match[1]) <= days[month - 1]:
                        return []
                    partial_day = True
                    position = match.end()
                    continue
                if match := _CLOCK.match(text, position):
                    if partial_time:
                        return []
                    partial_time = True
                    position = match.end()
                    continue
            if dates and (match := dates.match(text, position)):
                for i, key in enumerate(pair, 1):
                    add(key, _day(match[i]), match.span(i))
                position = match.end()
                continue
            candidates = [(key, m, value) for key, pattern, value in rules
                          if (m := pattern.match(text, position))]
            if not candidates:
                match = skip.match(text, position)
                if not match:
                    return []
            else:
                if len(candidates) != 1:
                    return []
                key, match, value = candidates[0]
                if value is None:
                    if not matches_count_form(match[1], lexicon["fields"][key]):
                        return []
                    value = _literal(specs[key]["type"], match[1])
                add(key, value, match.span(1))
            position = match.end()
    except (ValueError, KeyError):
        return []
    if (partial_day or partial_time) and not result.keys() <= set(lexicon.get("partial_fields", ())):
        return []
    return list(result.values())
