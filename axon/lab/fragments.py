"""Reproducible field evidence from a complete statement or a bounded inquiry.

No profile defaults, clock, persistence or pricing. A partial date range is
provisional and cannot appear in the patch until the year is supplied.
"""
from datetime import date
import re

from .assistant import _AMBIGUOUS, _public, staff_reason
from .language import _MONTH, _options, extract, per_unit


_ASK = _options((
    "сколько стоит", "сколько будет стоить", "сколько это стоит", "сколько выйдет",
    "какая цена", "какая стоимость", "какова стоимость", "подскажите цену", "подскажите стоимость",
    "есть ли", "есть ли места", "есть места",
    "what is the price", "how much", "how much is", "is there availability",
))
_START = re.compile(
    rf"^\s*(?:(?:а|здравствуйте|подскажите|пожалуйста|добрый день|hello)[\s,!.]+){{0,2}}"
    rf"{_ASK}(?=[\s,:])[: ,]*", re.I)
_END = re.compile(rf"(?<!\w)(?:{_ASK}|сколько всего|есть|доступно|свободно)\s*$", re.I)


def _statement(text):
    """A question mark requires an explicit inquiry, never e.g. 'two or three?'."""
    text = text.rstrip()
    question = text.endswith("?")
    if question:
        text = text[:-1]
    if _AMBIGUOUS.search(text):
        return None
    lead = _START.match(text)
    tail = _END.search(text)
    if (lead and tail) or (question and not (lead or tail)):
        return None
    if lead:
        return " " * lead.end() + text[lead.end():]
    return text[:tail.start()] if tail else text


def interval_match(text, pair, lexicon):
    """Only one shared month. Never project a year across a month boundary."""
    starts = _options(lexicon["fields"][pair[0]].get("prefixes", ()))
    month = _options(_MONTH)
    pattern = re.compile(
        rf"(?<![\w+–—-])(?<!\d[.,])"
        rf"(?:(?:поменяйте|измените|перенесите)\s+(?:даты\s+)?на\s+)?"
        rf"(?:{starts}(?:\s*[:=]\s*|\s+))?"
        rf"(?P<left>[0-9]{{1,2}}(?:\s+{month})?)(?:\s*[-–—]\s*|\s+(?:по|до|to)\s+)"
        rf"(?P<right>[0-9]{{1,2}}\s+{month}(?:\s+[0-9]{{4}})?)"
        rf"(?P<suffix>\s+(?:года|год|г\.))?(?!\w)", re.I)
    matches = list(pattern.finditer(text))
    if len(matches) > 1:
        raise ValueError("multiple dates")
    return matches[0] if matches else None


def _calendar(match, pair):
    first, *left_month = match["left"].casefold().split()
    last, name, *year = match["right"].casefold().split()
    month = _MONTH[name]
    days = [int(first), int(last)]
    if (left_month and _MONTH[left_month[0]] != month) or days[0] >= days[1]:
        raise ValueError("unsupported interval")
    if not year:
        if match["suffix"]:
            raise ValueError("missing year")
        for day in days:
            date(2000, month, day)  # A leap day remains conditional on the actual year.
        return {}, {}, {"month": month, "days": days, "keys": list(pair)}
    # For "10–12 февраля 2027" the left span identifies the first day and
    # the right span supplies the shared month/year. Validate the pair together.
    patch = {key: date(int(year[0]), month, day).isoformat() for key, day in zip(pair, days)}
    spans = {key: list(match.span(group)) for key, group in zip(pair, ("left", "right"))}
    return patch, spans, None


def _only_fillers(text, lexicon):
    # A rejected alias (e.g. a collision between two choices) cannot be
    # reclassified as a filler merely because a dictionary uses it twice.
    aliases = {" ".join(a.casefold().split()) for terms in lexicon["fields"].values()
               for a in terms.get("aliases", {})}
    neutral = [s for s in lexicon.get("fillers", ()) if " ".join(s.casefold().split()) not in aliases]
    token = re.compile(r"[\s,.!;]+|" + _options(neutral) + r"(?!\w)", re.I)
    pos = 0
    while pos < len(text):
        part = token.match(text, pos)
        if not part:
            return False
        pos = part.end()
    return True


def parse(text, fields, lexicon):
    """Return {patch, spans, dates} or None. Every non-filler must be accounted for."""
    if (not isinstance(text, str) or not 0 < len(text) <= 8000 or not lexicon
            or not lexicon.get("fields") or staff_reason(text) or per_unit(text, lexicon)):
        return None
    statement = _statement(text)
    if not statement:
        return None
    public = [f for f in fields if f["id"] in lexicon["fields"]
              and _public({"title": "", **f}, set())]
    date_ids = {f["id"] for f in public if f["type"] == "date"}
    pair = lexicon.get("range", ())
    if pair and (len(pair) != 2 or len(set(pair)) != 2 or not set(pair) <= date_ids):
        return None
    # A time or slot that the profile cannot express must never silently vanish.
    strict = {**lexicon, "partial_dates": False}
    patch, spans, dates = {}, {}, None
    parts = [(0, statement)]
    try:
        if pair:
            interval = interval_match(statement, pair, strict)
            if interval:
                patch, spans, dates = _calendar(interval, pair)
                parts = [(0, statement[:interval.start()]), (interval.end(), statement[interval.end():])]
        for offset, part in parts:
            changes = extract(part, public, strict, None)
            if not changes and not _only_fillers(part, strict):
                return None
            for change in changes:
                key = change["field"]
                if key in patch or (dates and key in pair):
                    return None
                patch[key] = change["value"]
                spans[key] = [offset + i for i in change["span"]]
    except (ValueError, KeyError):
        return None
    if len(pair) == 2 and set(pair) <= patch.keys() and patch[pair[0]] >= patch[pair[1]]:
        return None
    if not patch and not dates:
        return None
    return {"patch": patch, "spans": spans, "dates": dates}
