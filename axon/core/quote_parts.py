"""A short message can be cited by a pair of source labels on quotation repair.

Only copies the exact span of evidence from the original turn. Field attribution, uniqueness,
negation, corrections and conflicts still belong to the normal validators.
"""
from copy import deepcopy
import re
from string import ascii_uppercase

HELP = """
For this quotation repair, quote_parts labels the current untrusted text in order,
including punctuation. Prefer a label range in evidence instead of retyping words.
Use #A:C for the contiguous original excerpt from A through C inclusive, #B:B for B
alone. Pick the range that actually supports the field, preserving qualifiers. Labels
are not values or customer data. Never use them for field, ask, intent or value.
If a phrase is repeated, include enough context to identify it uniquely. Keep the
same rules for corrections, negations, complete clauses and independent changes.
If the exact excerpt cannot be represented by a range, copy it verbatim."""


def parts(text):
    if len(text) > 512 or "#" in text:
        return {}
    pieces = list(re.finditer(r"\w+|[^\w\s]", text))
    if not 1 <= len(pieces) <= len(ascii_uppercase):
        return {}
    return dict(zip(ascii_uppercase, pieces))


def expand(answer, text):
    # Only invoked when the sent request contained the complete source map.
    slots = parts(text)
    changes = answer.get("changes")
    if not slots or type(changes) is not list or not changes or answer.get("intent") not in ("update","supplement"):
        return answer
    result = deepcopy(answer)
    for change in result["changes"]:
        evidence = change.get("evidence") if type(change) is dict else None
        if type(evidence) is not str or not evidence.startswith("#"):
            continue
        ref = re.fullmatch(r"#([A-Z]):([A-Z])", evidence)
        if not ref or ref[1] not in slots or ref[2] not in slots or ref[1] > ref[2]:
            raise ValueError("invalid_evidence_range")
        start, end = slots[ref[1]].start(), slots[ref[2]].end()
        fragment = text[start:end]
        if not any(c.isalnum() for c in fragment):
            raise ValueError("empty_evidence_range")
        change["evidence"] = fragment
    return result
