"""Unconfirmed information about a stay. This module cannot price or book."""
from datetime import date
import re

from . import fragments, speech
from .language import _NUMBER, _WORDS

_GROUP = re.compile(
    rf"(?<!\w)(?:(?:на|для|нас)\s+({_NUMBER})(?:\s+(?:гостя|гостей|человек|человека))?"
    rf"|({_NUMBER})\s+(?:гостя|гостей|человек|человека))(?!\w)", re.I)
_DURATION = re.compile(rf"(?:на\s+)?({_NUMBER})\s+(?:ночь|ночи|ночей)[.!]?", re.I)


def _number(raw):
    return int(raw) if raw.isascii() and raw.isdigit() else _WORDS[raw.casefold()]


def duration_matches(text, facts):
    if not facts.get("check_in") or not facts.get("check_out"):
        return False
    match = _DURATION.fullmatch(text.strip())
    if not match:
        return False
    days = date.fromisoformat(facts["check_out"]) - date.fromisoformat(facts["check_in"])
    return days.days == _number(match[1])


def confirmed_total(facts):
    if "adults" not in facts or "children_ages" not in facts:
        return None
    ages = facts["children_ages"]
    return facts["adults"] + (0 if ages == "none" else len(ages.split(",")))


def party_interval(text, context):
    """An isolated party size is neither an adult count nor a room count.

    Keep a single calendar interval, never an unknown product. One unresolved
    name forces an explicit selection before quoting. All other residue fails.
    """
    if context["facts"] or len(text) > 300:
        return None
    vocab = context["lexicon"]
    parts = speech.inquiry_body(text, vocab)
    if not parts:
        return None
    start, body = parts
    groups = list(_GROUP.finditer(body))
    if len(groups) != 1:
        return None
    group, = groups
    if (group[1] and group[1].casefold() not in {"двоих", "троих", "четверых", "пятерых"}
            and not re.search(r"\b(?:гостя|гостей|человек|человека)\b", group[0], re.I)):
        return None
    count = _number(group[1] or group[2])
    if not 1 <= count <= 12:
        return None
    # Remove the group in-place to preserve original string coordinates.
    masked = body[:group.start()] + " " * len(group[0]) + body[group.end():]
    public = [f for f in context["fields"] if f["id"] not in context["private"]]
    parsed = fragments.parse(masked, public, vocab)
    unresolved = False
    if not parsed:
        # Unknown free text may only be a single unconfirmed label. No
        # alternative, amount, second day or arbitrary clause may be dropped.
        try:
            interval = fragments.interval_match(masked, vocab["range"], vocab)
        except ValueError:
            return None
        if not interval:
            return None
        label = (masked[:interval.start()] + " " + masked[interval.end():]).strip(" .!,")
        if not re.fullmatch(r"[А-ЯЁA-Z][а-яёa-z-]{2,40}", label):
            return None
        if re.search(r"\b(?:сегодня|завтра|послезавтра|скидк\w*|оплат\w*|верните|дешевле|"
                     r"отмен\w*|завтрак\w*|дет\w*|реб[её]н\w*|взросл\w*|номер\w*)\b", label, re.I):
            return None
        parsed = fragments.parse(interval[0], public, vocab)
        unresolved = True
    if not parsed or not parsed["dates"] or set(parsed["patch"]) - {"category"}:
        return None
    key = 1 if group[1] else 2
    return {"total": count, "span": [start + i for i in group.span(key)], "dates": parsed["dates"],
            "patch": parsed["patch"], "unresolved": unresolved,
            "spans": {k: [start + n for n in span] for k, span in parsed["spans"].items()}}

