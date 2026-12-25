"""Corroborate repeated public quantities in read-only duration questions."""
import re

from architecture.profiles.validator import require
from .cardinals import magnitudes
from .evidence import whole_number


def targets(packet):
    """An adapter may supply a derived reference, never a second value for a known fact."""
    result = {}
    for spec in packet["fields"]:
        if spec.get("private"):
            continue
        key = spec["id"]
        value = packet["facts"].get(key)
        if spec["type"] == "number":
            if key not in packet["facts"]:
                value = packet.get("preview_counts", {}).get(key)
            if type(value) is not int or not spec["min"] <= value <= spec["max"]:
                continue
        elif "integer_list" in spec and type(value) is str and re.fullmatch(r"[0-9]{1,2}", value):
            # A single attribute can be reaffirmed. Never infer a list from a subset.
            value = int(value)
            limits = spec["integer_list"]
            if not limits["min"] <= value <= limits["max"]:
                continue
        else:
            continue
        if 0 <= value <= 99:
            result["same:" + key] = value
    return result


def _span(text, quote):
    start = text.find(quote)
    end = start + len(quote)
    require(start >= 0 and text.rfind(quote) == start
            and (not start or not text[start - 1].isalnum() or not quote[0].isalnum())
            and (end == len(text) or not text[end].isalnum() or not quote[-1].isalnum()),
            "preview_conflict")
    return start, end


def _number(text, quote, start, value):
    """Keep every unrelated character visible to the ordinary contradiction checks."""
    digits = list(re.finditer(r"\d+", quote))
    words = magnitudes(quote)
    if digits:
        require(len(digits) == 1 and not words and digits[0][0] == str(value), "preview_conflict")
        left, right = digits[0].span()
    elif words:
        tokens = [m for m in re.finditer(r"[^\W\d_]+", quote) if magnitudes(m[0])]
        require(words == [value] and tokens, "preview_conflict")
        left, right = tokens[0].start(), tokens[-1].end()
    else:
        # A language form unknown to the contradiction detector gives no
        # permission to mask anything. Keep it intact for both ordinary checks.
        require(any(c.isalpha() for c in quote), "preview_conflict")
        return start, start
    require(any(c.isalpha() for c in quote[:left] + quote[right:]), "preview_conflict")
    left, right = start + left, start + right
    require((not left or not text[left-1].isalnum()) and
            (right == len(text) or not text[right].isalnum()) and
            not re.search(r"[№#＃+\-−@]\s*$", text[:left]) and
            not re.match(r"\s*[%％‰]", text[right:]) and whole_number(text, left, right),
            "preview_conflict")
    return left, right


def without_repeats(packet, repeats, protected):
    """Only independently cited, disjoint confirmations can be excluded from a preview."""
    text = packet["text"]
    allowed = targets(packet)
    occupied = [_span(text, quote) for quote in protected]
    masked = text
    for item in repeats:
        value = allowed.pop(item["field"], None)
        require(type(value) is int and type(item["value"]) is int and item["value"] == value,
                "preview_conflict")
        quote = item["evidence"]
        a, b = _span(text, quote)
        require(all(b <= left or a >= right for left, right in occupied), "preview_conflict")
        occupied.append((a, b))
        left, right = _number(text, quote, a, value)
        masked = masked[:left] + " " * (right - left) + masked[right:]
    return dict(packet, text=masked)
