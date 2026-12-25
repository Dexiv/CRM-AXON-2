"""Mechanical guards on untrusted readings, independent of the language and field IDs."""
import re

from architecture.profiles.validator import require, valid_value
from .evidence import whole_number
from .cardinals import magnitudes

_MARKED = re.compile(r"[№#＃]\s*(\d+)(\w*)")
_REPLY = re.compile(r"\s*(\d+)\s*[.!]?\s*")
_OPERAND = re.compile(r"[+\-−]?\d+")
_DELTA = re.compile(r"([+-][1-9][0-9]{0,18})N")
_INTEGER = re.compile(r"(?:0|-?[1-9][0-9]{0,18})")


def reference_choices(packet):
    """A mentioned number can veto a conflicting target, never authorize one."""
    return eligible([str(c["number"]) for c in packet["cases"]], packet["selected"],
                    packet["text"], packet["previous"])


def unknown_marker(packet):
    """Check only explicit references, never guess whether a bare number is an ID."""
    if not _MARKED.search(packet["text"]):
        return False
    visible = [str(case[k]) for case in packet["cases"]
               for k in ("number", "draft_number") if k in case]
    return not eligible(visible, None, packet["text"], None)


def has_unmarked_number(text):
    """A numeric token outside a labelled case ID may be an operand."""
    return any(c.isdecimal() for c in _MARKED.sub("", text))


def eligible(cases, selected, text, previous):
    mentions = []
    for marker in _MARKED.finditer(text):
        # A suffix could be part of an external identifier, even if its
        # numeric prefix happens to be a visible conversation-local number.
        if marker[2]:
            return []
        mentions.append(marker[1])
    if previous and selected is None and len(cases) > 1:
        reply = _REPLY.fullmatch(text)
        if reply:
            mentions.append(reply[1])
    if any(len(k) > 12 for k in mentions):
        return []
    marked = {str(int(k)) for k in mentions}
    if not marked.issubset(cases):
        return []
    return [k for k in cases if (not marked or k in marked)
            and (selected is None or k == str(selected))]


def _operands(source, left, right, bare_reply):
    """Check original boundaries before trusting a verbatim substring."""
    if bare_reply:
        raise ValueError("numeric_conflict")
    source = source.replace("−","-")  # one code point, keep original offsets
    marked = {m.start(1) for m in _MARKED.finditer(source)}
    literals = []
    for match in _OPERAND.finditer(source, left, right):
        start, end = match.span()
        if start in marked:
            continue
        require((not start or not source[start-1].isdecimal())
                and (end == len(source) or not source[end].isdecimal())
                and whole_number(source,start,end), "partial_number")
        token = match[0]
        require(len(token) <= 20, "numeric_conflict")
        literals.append((int(token),token.startswith(("+","-"))))
    if not literals and any(c.isdecimal() for c in source[left:right]):
        # A reference alone is not an operand. Other words may carry a
        # spelled-out amount; their meaning still requires two readings.
        rest = _MARKED.sub("",source[left:right])
        require(any(c.isalpha() for c in rest) and not any(c.isdecimal() for c in rest),
                "numeric_conflict")
    return literals


def validate_operand(packet, excerpt, amount, *, delta):
    """The quote must match the magnitude and any explicit sign, without clipping."""
    if not any(c.isdecimal() for c in excerpt):
        # A post-submission citation can also contain an object reference
        # ("the blue one"). Binding it to a case still needs the separate
        # target and current-turn checks, just as with multiple digits below.
        words = magnitudes(excerpt)
        require(not words or abs(amount) in words, "numeric_conflict")
    for current, source in ((True,packet["text"]),(False,packet["previous"] or "")):
        left = source.find(excerpt)
        if left < 0:
            continue
        bare = (current and packet["previous"] and packet["selected"] is None
                and len(packet["cases"]) > 1 and _REPLY.fullmatch(source))
        # An isolated digit may occur as both a reference and a quantity.
        # Require a longer citation instead of guessing its provenance.
        if any(c.isdecimal() for c in excerpt):
            require(source.find(excerpt,left+1) < 0, "partial_number")
        numbers = _operands(source,left,left+len(excerpt),bare)
        if numbers:
            expected = abs(amount) if delta else amount
            require(any((n == amount and (delta or n < 0)) if signed else n == expected
                        for n,signed in numbers), "numeric_conflict")


def number(spec, original, value, packet, excerpt):
    match = _DELTA.fullmatch(value)
    if match:
        require(type(original) is int and valid_value(spec,original), "quantity")
        amount = int(match[1])
        result = original + amount
    else:
        require(_INTEGER.fullmatch(value), "number")
        amount = result = int(value)
    validate_operand(packet,excerpt,amount,delta=bool(match))
    require(valid_value(spec,result) and result != original, "quantity")
    return result, bool(match)
