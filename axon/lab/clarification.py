"""A provisional date range cannot affect a quote until the missing year arrives."""
from datetime import date
import re

from .assistant import human_request
from .language import _MONTH

_SHORT = re.compile(
    r"(?:(?:поменяйте|измените|перенесите)\s+на\s+)?(?:с\s+)?"
    r"([0-9]{1,2})(?:\s*[-–—]\s*|\s+(?:по|до)\s+)([0-9]{1,2})\s+([а-яё]+)", re.I)
_YEAR = re.compile(r"(?:в\s+)?([12][0-9]{3})(?:-м)?(?:\s+г(?:од[ау]?)?\.?)?[.!]?", re.I)
_YEAR_THEN_FIELDS = re.compile(
    r"^\s*(?:в\s+)?([12][0-9]{3})(?:-м)?(?:\s+г(?:од[ау]?)?\.?)?(?:\s*[,;]\s*|\s+и\s+|\s+)(\S.*)$", re.I)
_DATE_HINT = re.compile(
    r"\b(?:" + "|".join(_MONTH) + r"|сегодня|завтра|послезавтра|дат\w*|заезд\w*|выезд\w*|"
    r"перен\w*|today|tomorrow)\b|\d\s*[-–—./]\s*\d|\b(?:с|до|по)\s+\d", re.I)


def mentions_date(text):
    return bool(_DATE_HINT.search(text))


def candidate(text, context):
    keys = context.get("lexicon", {}).get("range", ())
    if len(keys) != 2 or human_request(text):
        return None
    # Only a standalone interval is accepted. Never discard an extra condition,
    # infer a missing month across New Year or interpret a headcount as a day.
    match = _SHORT.fullmatch(text.strip(" .!?"))
    if not match:
        return None
    first, last, word = match.groups()
    month = _MONTH.get(word.casefold())
    if not month or int(first) >= int(last):
        return None
    try:
        for day in (first, last):
            date(2000, month, int(day))  # allow leap day pending an actual year
    except ValueError:
        return None
    return {"month": month, "days": [int(first), int(last)], "keys": list(keys)}


def complete(text, pending):
    answer = _YEAR.fullmatch(text.strip())
    if answer:
        return {key: date(int(answer[1]), pending["month"], day).isoformat()
                for day, key in zip(pending["days"], pending["keys"], strict=True)}
    return None


def continue_range(text, pending, context):
    """Accept the year with extra named facts only if the complete reply is clear."""
    from .fragments import parse
    from .speech import parse as spoken

    dates = complete(text, pending)
    if dates:
        return dates, {}
    more = _YEAR_THEN_FIELDS.fullmatch(text)
    if not more or human_request(text):
        return None, {}
    public = [f for f in context["fields"] if f["id"] not in context["private"]]
    details = (parse(more[2], public, context["lexicon"])
               or spoken(more[2], public, context["lexicon"]))
    if not details or details["dates"] or set(pending["keys"]).intersection(details["patch"]):
        return None, {}
    dates = complete(more[1], pending)
    offsets = {key: [more.start(2) + v for v in span] for key, span in details["spans"].items()}
    return {**dates, **details["patch"]}, offsets
