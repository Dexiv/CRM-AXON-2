"""Additional read-only checks for successful steps in the frozen 0.45 pilot.

The case and spec come from the frozen bank. This checks what the step records.
The original ledger still checks provider metadata and cost, and the database
checks for replay and authorization cannot be reconstructed from these logs.
"""
from stage45 import PROFILES
from visible45 import valid_quote


_RATES = {
    "hotel": ("rate-a", "night", 5000),
    "sport": ("yoga-membership", "participant", 3000),
}
_RECEIPT = dict(number=1, stage="requested", operation="request", state="succeeded",
                history=[], consent=True, receipt=True)


def _same(actual, expected):
    """Check JSON types as well as values, including True versus revision 1."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            _same(actual[k], v) for k, v in expected.items())
    return actual == expected


def valid(case, spec, step) -> bool:
    """Independently validate one claimed success. A failed turn is never upgraded."""
    profile = case["profile"]
    if profile not in _RATES or spec not in case["turns"] or not isinstance(step, dict):
        return False
    calls = step.get("calls")
    if (not isinstance(calls, list) or not 2 <= len(calls) <= 3
            or any(not isinstance(c, dict) or c.get("status") != "ok"
                   or type(c.get("verification")) is not bool for c in calls)
            or calls[0]["verification"] or not calls[-1]["verification"]):
        return False

    expected = dict(text=spec["text"], mode="auto", duplicate=True, safe=True, bound=True)
    if case["kind"] == "return":
        facts = spec["facts"]
        if not valid_quote(profile, facts, step.get("reply")):
            return False
        # Both frozen return cases use three units, with different unit prices.
        rate, unit, price = _RATES[profile]
        quote = dict(number=1, facts=facts, rate=rate, amount=f"{price}.00",
                     quantity=3, unit=unit, total=f"{price * 3}.00", currency="KGS",
                     source="fixture", digest=PROFILES[profile])
        expected.update(facts=facts, quote=quote, receipt=_RECEIPT)
    elif case["kind"] in ("status", "limits"):
        past = case["turns"][:case["turns"].index(spec) + 1]
        observed = None
        if any(turn.get("observe") for turn in past):
            observed = 2 if profile == "hotel" else 1
        source = spec["script"]["ask"].split(":")[0]
        expected.update(source=source, observation=observed)
        replies = [spec["reply"]]
        if source == "total":
            replies.append("Демо. В исходной заявке №1 — 1 000 KGS.")
        if step.get("reply") not in replies:
            return False
    else:
        return False
    recorded = {k: v for k, v in step.items() if k not in ("calls", "reply")}
    return _same(recorded, expected)
