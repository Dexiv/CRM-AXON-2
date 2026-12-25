"""Calendar arithmetic on original public facts. No language or industry rules."""
from datetime import date, timedelta
import re

from architecture.profiles.validator import require, valid_value
from .relative import exact

PERIOD = ":period"


def source(packet, excerpt):
    """Use exactly one original citation. A clipped word can reverse a date."""
    sources = [(name, packet.get(name) or "") for name in ("text", "previous")]
    hits = [(name, text, text.find(excerpt)) for name, text in sources if excerpt in text]
    require(len(hits) == 1, "evidence")
    name, text, left = hits[0]
    right = left + len(excerpt)
    require(text.rfind(excerpt) == left and "\n" not in excerpt
            and not (left and text[left-1].isalnum() and excerpt[0].isalnum())
            and not (right < len(text) and text[right].isalnum() and excerpt[-1].isalnum()),
            "evidence")
    return name, text, left, right


def anchored(packet, token, excerpt):
    """Resolve from the cited turn's day. A selector cannot re-date an earlier edit."""
    name, text, left, right = source(packet, excerpt)
    day = packet.get("today" if name == "text" else "previous_today")
    require(valid_value({"type":"date"}, day) and "@" not in excerpt
            and not (left and text[left-1] == "@")
            and any(c.isalpha() for c in excerpt), "date_conflict")
    try:
        target = exact(token, date.fromisoformat(day))
    except (OverflowError, ValueError):
        raise ValueError("date_conflict") from None
    digits = re.findall(r"\d+", excerpt)
    require(not digits or (digits == [token[2:]]
                           and not re.search(r"[№#＃+\-−]\s*$", text[:left+excerpt.index(digits[0])])
                           and not any(m.start() < right and m.end() > left for m in _LITERAL.finditer(text))),
            "date_conflict")
    return target.isoformat(), (name, token, left, right)


_LITERAL = re.compile(r"(?<!\d)(?:(\d{4})-(\d{2})-(\d{2})|"
                      r"(\d{1,2})([./])(\d{1,2})(?:\5(\d{4}))?)(?!\d)")


def literal(packet, original, value, excerpt):
    """Require a quoted calendar day even if both models suggest the same ISO date."""
    _, text, left, right = source(packet, excerpt)
    require(valid_value({"type":"date"}, value), "date_conflict")
    target = date.fromisoformat(value)
    # Omitting an adjacent year from a citation must not revive the old one.
    require(not re.match(r"\s*,?\s*\d{4}(?![\d-])", text[right:]), "date_conflict")
    matches = [m for m in _LITERAL.finditer(text) if m.start() < right and m.end() > left]
    if matches:
        require(len(matches) == 1, "date_conflict")
        match = matches[0]
        require(left <= match.start() and match.end() <= right, "date_conflict")
        year = match[1] or match[7]
        require(target.day == int(match[3] or match[4]) and target.month == int(match[2] or match[6])
                and (int(year) == target.year if year else original and original[:7] == value[:7]),
                "date_conflict")
        return
    # A written month is interpreted independently by both readers. Without
    # a year only an edit within the same submitted month is supported.
    years = re.findall(r"(?<!\d)\d{4}(?!\d)", excerpt)
    require(any(c.isalpha() for c in excerpt) and
            (years == [value[:4]] if years else original and original[:7] == value[:7]),
            "date_conflict")
    days = [m for m in re.finditer(r"(?<![\d:])\d{1,2}(?![\d:])", text)
            if left <= m.start() and m.end() <= right and int(m[0]) == target.day
            and not re.search(r"[№#＃+\-−]\s*$", text[:m.start()])]
    require(len(days) == 1, "date_conflict")


def boundaries(fields):
    """Only a pair explicitly declared by the adapter can move as a unit."""
    roles = {role: [f["id"] for f in fields if f["type"] == "date" and f.get("boundary") == role]
             for role in ("start", "end")}
    if all(len(ids) == 1 for ids in roles.values()) and roles["start"] != roles["end"]:
        return roles["start"][0], roles["end"][0]
    return ()


_PROTOCOL = re.compile(r"[+\-−][0-9]+[DWN]\b|@[A-Za-z][\w.]*",re.I)


def shift_source(packet, value, excerpt):
    """Compare the operand and its actual turn, even for equivalent days/weeks."""
    name, text, left, right = source(packet, excerpt)
    require(not any(m.start() < right and m.end() > left for m in _PROTOCOL.finditer(text))
            and any(c.isalpha() for c in excerpt), "evidence")
    require(not any(m.start() < right and m.end() > left for m in _LITERAL.finditer(text)),
            "date_conflict")
    days = int(value[:-1]) * (7 if value.endswith("W") else 1)
    return name, ("shift", days), left, right


def move(original, value):
    match = re.fullmatch(r"([+-])([1-9][0-9]{0,6})([DW])", value)
    require(match, "format")
    require(valid_value({"type":"date"}, original), "shift")
    sign, amount, unit = match.groups()
    days = int(amount) * (7 if unit == "W" else 1)
    try:
        return (date.fromisoformat(original) + timedelta(days=days if sign == "+" else -days)).isoformat()
    except OverflowError:
        raise ValueError("shift") from None


def project(key, value, fields, facts):
    """Expand one relative operation before comparing the two readings."""
    if key != PERIOD:
        require(any(f["id"] == key and f["type"] == "date" for f in fields), "shift")
        return {key: move(facts.get(key), value)}
    pair = boundaries(fields)
    require(pair, "shift")
    result = {k: move(facts.get(k), value) for k in pair}
    require(result[pair[0]] < result[pair[1]], "shift")
    return result
