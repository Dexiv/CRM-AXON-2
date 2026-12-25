"""Contradiction checks for cited quantities. Never infer an intent, field or CRM value."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
from unicodedata import normalize

RESOURCE = Path(__file__).resolve().parents[1] / "language" / "cardinals.json"
DIGEST = "3cca898e7a6d511b0a3143962a32600ece8ec426ecc05c5d4b2de57b62b80b6c"
_WORD = re.compile(r"[^\W\d_]+")


class Contradiction(ValueError):
    def __init__(self, field):
        super().__init__("numeric_conflict")
        self.field = field


def _normal(text):
    return normalize("NFKC", text).casefold().replace("\u0301", "").replace("ё", "е")


@lru_cache(maxsize=1)
def _index():
    raw = RESOURCE.read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError("unverified numeric data")
    values = {}
    for table in json.loads(raw)["languages"].values():
        for term, value in table.items():
            values.setdefault(_normal(term), set()).add(value)
    return {word: next(iter(items)) for word, items in values.items() if len(items) == 1}


def magnitudes(excerpt):
    """Only unambiguous atomic cardinals and adjacent tens plus units."""
    text = _normal(excerpt)
    index = _index()
    previous = None
    values = []
    for match in _WORD.finditer(text):
        n = index.get(match[0])
        if n is None:
            continue
        if (previous is not None and text[previous:match.start()].strip() in ("", "-")
                and 20 <= values[-1] <= 90 and values[-1] % 10 == 0 and 0 < n < 10):
            values[-1] += n
        else:
            values.append(n)
        previous = match.end()
    return values


def compatible(excerpt, amount):
    """An unsupported expression carries no independent evidence of a quantity."""
    values = magnitudes(excerpt)
    return all(n == amount for n in values)


def check(spec, raw, excerpt):
    if raw is None:
        return
    if spec["type"] == "number":
        if not any(c.isdecimal() for c in excerpt) and not compatible(excerpt, abs(int(raw))):
            raise Contradiction(spec["id"])
    elif "integer_list" in spec:
        if raw in spec.get("codes", ()):
            if any(magnitudes(excerpt)):
                raise Contradiction(spec["id"])
        elif not any(c.isdecimal() for c in excerpt):
            if not raw.isdecimal() or magnitudes(excerpt) != [int(raw)]:
                raise Contradiction(spec["id"])
    elif spec["type"] == "date" and re.fullmatch(r"@N[1-9][0-9]?", raw):
        if not compatible(excerpt, int(raw[2:])):
            raise Contradiction(spec["id"])
