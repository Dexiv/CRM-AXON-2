"""Mechanical contradiction checks. The model still interprets natural language."""
import re
from unicodedata import normalize


def _fold(text):
    return normalize("NFKC", text).casefold()


def _options(spec):
    if spec["type"] == "boolean":
        return ("true", "false")
    if spec["type"] == "choice":
        return spec["values"]
    return spec.get("codes", ())


def _literals(folded, excerpt):
    # A long label containing another option counts only once.
    literals = sorted(folded, key=lambda o: (-len(o), o))
    pattern = r"(?<!\w)(?:" + "|".join(map(re.escape, literals)) + r")(?!\w)"
    return set(re.findall(pattern, excerpt))


def competing_options(spec, text):
    """Only identify a need for review. Do not decide which option was meant."""
    options = _options(spec)
    return len(options) > 1 and len(_literals({_fold(o) for o in options}, _fold(text))) > 1


def broad_choice(text, fields, proposal):
    """A literal option inside a wider quote proves only the option, not the other words."""
    for spec in fields:
        key = spec["id"]
        if spec["type"] != "choice" or not isinstance(proposal.patch.get(key), str):
            continue
        left, right = proposal.spans[key]
        excerpt = _fold(text[left:right])
        option = _fold(proposal.patch[key])
        match = re.search(r"(?<!\w)" + re.escape(option) + r"(?!\w)", excerpt)
        if match and any(c.isalnum() for c in excerpt[:match.start()] + excerpt[match.end():]):
            return True
    return False


def consistent_option(spec, raw, text, start, end):
    """A literal declared option outranks an incompatible inferred value."""
    options = _options(spec)
    if not options:
        return True
    # Expand partial words so a cropped 'L' cannot silently change 'XL'.
    left, right = start, end
    while left and text[left - 1].isalnum() and text[left].isalnum():
        left -= 1
    while right < len(text) and text[right - 1].isalnum() and text[right].isalnum():
        right += 1
    excerpt = _fold(text[left:right]).strip()
    folded = {_fold(o) for o in options}
    value = _fold(raw)
    if excerpt in folded:
        return value == excerpt
    found = _literals(folded, excerpt)
    return not found or value in found


# A number may have been cropped out of a larger expression. Check the
# original context at the digits, even when evidence also contains words.
_JOIN = r"(?:[/⁄:–—−…-]|\.{2,})"
_LEFT = re.compile(r"(?:[+\-−]|\d[.,]|\d\s*" + _JOIN + r"\s*)$")
_RIGHT = re.compile(r"(?:[.,]\d|\s*[%％‰]|\s*" + _JOIN + r"\s*\d|\s+\d{3}(?!\d))")


def whole_number(text, start, end):
    digits = re.search(r"[+-]?\d+", text[start:end])
    if not digits:
        return True
    before = text[:start + digits.start()]
    after = text[start + digits.end():]
    if len(digits[0]) == 3 and re.search(r"\d\s+$", before):
        return False
    return not (_LEFT.search(before) or _RIGHT.match(after))


_CLAUSE_END = re.compile(r"(?<!\d)[,.]|[,.](?!\d)|[;!?\n\r？！]|$")


def complete_withdrawal(text, start, end, spans):
    """Require an intact assertion, even when two readers clip the same negation.

    Punctuation alone cannot distinguish an instruction from reported speech.
    It can reject fragments and direct questions, including a cropped final '?'.
    """
    content = [i for i in range(start, end) if text[i].isalnum()]
    if not content:
        return False
    first, last = content[0], content[-1]
    left = 0
    for marker in _CLAUSE_END.finditer(text):
        right = marker.start()
        if right > first and left <= last:
            if (marker[0] in ("?", "？") or any(c.isalnum() for c in text[left:first])
                    or any(c.isalnum() for c in text[last+1:right])):
                return False
        left = marker.end()
        if right > last:
            break
    # Punctuation clusters belong to the same utterance even if cropped.
    tail = text[last+1:]
    if re.search(r"[?？؟]", text[start:end]) or re.match(r"[^\w\n\r]*[?？؟]", tail):
        return False
    # A comma alone cannot separate an omitted condition. Require the
    # continuation through the next sentence boundary, or independent
    # evidence for a second change within that continuation.
    stop = re.search(r"(?<!\d)\.|\.(?!\d)|[;!?؟？！。\n\r]|$", tail)
    right = last + 1 + stop.start()
    if any(c.isalnum() for c in text[end:right]):
        return any(end <= a < right for a, _ in spans.values())
    return True


def clause_candidates(text):
    """Unranked verbatim options for repairing a clipped quantity citation."""
    segments = []
    start = 0
    for marker in _CLAUSE_END.finditer(text):
        value = text[start:marker.start()].strip()
        if any(c.isalnum() for c in value) and marker[0] not in ("?", "？"):
            segments.append(value)
        start = marker.end()
    return segments if 2 <= len(segments) <= 8 else []


def complete_quantity_clause(text, start, end):
    """A single quantity in a multi-clause reply needs its predicate and qualifiers.

    Punctuation establishes only the extent of the evidence, never its meaning.
    A separate question is not a competing assertion. Keep decimal digits together.
    """
    clauses = []
    left = 0
    for marker in _CLAUSE_END.finditer(text):
        right = marker.start()
        words = [i for i in range(left, right) if text[i].isalnum()]
        if words and marker[0] not in ("?", "？"):
            clauses.append((words[0], words[-1]))
        left = marker.end()
    if len(clauses) < 2:
        return True
    quoted = [i for i in range(start, end) if text[i].isalnum()]
    # A clarification may quote a complete sentence including an introductory
    # clause. Never cut through a clause at either end of the excerpt.
    return (bool(quoted) and any(quoted[0] == first for first, _ in clauses)
            and any(quoted[-1] == last for _, last in clauses))


_DAY = re.compile(r"(?<![\d:])(?:0?[1-9]|[12]\d|3[01])(?![\d:])")


def calendar_fragments(text, mixed):
    """Avoid recycling a superseded quantity from a different line as a day."""
    days, excluded = [], []
    offset = 0
    for line in text.splitlines(keepends=True):
        candidates = _DAY.findall(line)
        if mixed and "\n" in text and len(candidates) < 2 and not re.search(r"\d[./-]\d", line):
            excluded.append((offset, offset + len(line)))
        else:
            days.extend(candidates)
        offset += len(line)
    return days, excluded

