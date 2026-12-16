"""Clarifying questions only. Never produce facts, dates with inferred years or actions."""
import re

from .assistant import human_request
from .language import _MONTH, _options


_JOIN = r"(?:\s*[-–—]\s*|\s+(?:по|до|to)\s+)"
_MENTION = re.compile(
    rf"(?<![\w:/+–—-])(?<!\d[.,])(?:([0-9]{{1,2}}){_JOIN})?"
    rf"([0-9]{{1,2}})\s+({_options(_MONTH)})(?!\w)", re.I)
_YEAR = re.compile(r"(?<!\d)[12][0-9]{3}(?!\d)")
_UNCERTAIN = re.compile(r"\b(?:не|или|либо|вместо|or|not|instead)\b", re.I)
_MAX_DAY = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _hint(kind, question):
    return {"kind": kind, "prompt": question + " Напишите обе даты с годом через тире."}


def suggest(text, context):
    """Describe a yearless date mention without copying arbitrary text into a reply.

    Month names distinguish days from counts, times and amounts. Multiple possible
    periods never compete for selection. A leap day still needs an explicit year.
    """
    pair = (context.get("lexicon") or {}).get("range")
    if (not isinstance(pair, (list, tuple)) or len(pair) != 2
            or not all(isinstance(k, str) and k for k in pair) or pair[0] == pair[1]):
        return None
    if "fields" in context:
        date_ids = {f["id"] for f in context["fields"] if f["type"] == "date"}
        if not set(pair) <= date_ids:
            return None
    if not text or len(text) > 8000 or _YEAR.search(text) or human_request(text):
        return None
    mentions = list(_MENTION.finditer(text))
    if not mentions:
        return None
    if len(mentions) > 2 or _UNCERTAIN.search(text):
        return _hint("ambiguous_dates", "Какой период нужно проверить?")
    if len(mentions) == 2:
        left, right = mentions
        if left[1] or right[1] or not re.fullmatch(_JOIN, text[left.end():right.start()], re.I):
            return _hint("ambiguous_dates", "Какой период нужно проверить?")

    days = []
    for mention in mentions:
        month = _MONTH.get(mention[3].casefold())
        if not month:
            return None
        for day in (mention[1], mention[2]):
            if day is None:
                continue
            if not 1 <= int(day) <= _MAX_DAY[month - 1]:
                return _hint("invalid_date", "В календаре нет такой даты. Какой период нужен?")
            days.append((month, int(day)))

    labels = [f"{day:02d}.{month:02d}" for month, day in days]
    if len(days) == 1:
        return _hint("single_date", f"{labels[0]} — это начало или окончание периода?")
    first, last = labels
    if days[0] == days[1]:
        return _hint("ambiguous_dates", f"Дата {first} указана дважды. Какой период нужен?")
    if days[0] > days[1]:
        return _hint("reversed_range", f"В каком порядке идут даты {first} и {last}?")
    return _hint("yearless_range", f"Какой период вы имели в виду ({first}–{last})?")
