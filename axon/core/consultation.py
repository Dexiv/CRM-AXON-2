"""An approved topic can provide context. It never grants a transaction."""
from copy import deepcopy
from dataclasses import replace
import re

from .evidence import broad_choice, competing_options, complete_withdrawal

from .proposal import Proposal
from .validation_trace import note


def references(guides):
    return {ref: key for key, topic in guides.items()
            for ref in [key, *(key+"@"+lang for lang in topic["languages"])]}


def topics(settings, fields):
    # Do not put the business's replies in a model prompt.
    return {k: dict(scope=entry["scope"], languages=sorted(entry["answers"]))
            for k, entry in settings.get("guides", {}).items() if k in fields}


def resolve(settings, ref):
    key, _, language = ref.partition("@")
    options = settings.get("guides", {}).get(key, {}).get("answers", {})
    if not options:
        return None
    language = language or ("ru" if "ru" in options else sorted(options)[0])
    return (key, language, options[language]) if language in options else None


def read(packet, answer, attempt):
    from .reasoning import checked, uncovered
    ref = answer["ask"]
    topic = references(packet.get("guides", {})).get(ref)
    changes = answer["changes"]
    if not topic or answer["intent"] != "consult" or not isinstance(changes, list):
        raise ValueError("invalid_question")
    normalized = dict(intent="update" if changes else "clarify", ask="", changes=changes)
    value = checked(packet, normalized, attempt)
    if packet.get("calendar"):
        from .relative import parse
        expressions,dates=parse(packet,value.patch,value.spans)
        if expressions.keys()!=dates.keys():
            raise ValueError("ambiguous_period")
        value=replace(value,patch=value.patch|dates,period=expressions)
    if (topic in value.patch or not value.patch.keys().isdisjoint(packet["facts"])
            or any(v is None for v in value.patch.values())
            or not any(c.isalpha() for c in uncovered(packet["text"],value.spans))):
        raise ValueError("invalid_change")
    # The question cannot supply evidence for any additional fact, even if
    # both readers isolate the same fragment of a condition or negation.
    text = packet["text"]
    if broad_choice(text, packet["fields"], value):
        raise ValueError("option_conflict")
    for spec in packet["fields"]:
        key = spec["id"]
        if key not in value.patch:
            continue
        left, right = value.spans[key]
        before = re.split(r"(?<!\d)\.|\.(?!\d)|[;!?؟？！。\n\r]", text[:left])[-1]
        if (competing_options(spec, text) or any(c.isalnum() for c in before)
                or not complete_withdrawal(text, left, right, value.spans)):
            raise ValueError("invalid_change")
    return replace(value, reason="consultation", consult=ref)


def confirm(packet, answer, verifier):
    """Blind scope and field check. Both readings must support every addition."""
    fail = Proposal("handoff", {}, "verification_failed", 1)
    if verifier is None or not packet.get("guides"):
        return fail
    try:
        first = read(packet, answer, 1)
        other = verifier(deepcopy(packet))
        if other["intent"] in ("handoff","scope_review"):
            from .reasoning import checked
            return checked(packet,other,2)
        second = read(packet, other, 2)
        key = first.consult.partition("@")[0]
        if key != second.consult.partition("@")[0] or first.patch != second.patch or first.period!=second.period:
            note("verification","not_confirmed")
            return fail
        for field,(left,right) in first.spans.items():
            a,b = second.spans[field]
            # Allow differences in punctuation, never different evidence words.
            text = packet["text"]
            words = lambda s: "".join(c for c in s if c.isalnum())
            if not words(text[left:right]) or words(text[left:right]) != words(text[max(left,a):min(right,b)]) or (
                    words(text[left:right]) != words(text[a:b])):
                note("verification","evidence_mismatch",(field,))
                return fail
        note("verification","guide_verified",(key,))
        return first
    except (KeyError, TypeError, ValueError, TimeoutError):
        note("verification","not_confirmed")
        return fail
