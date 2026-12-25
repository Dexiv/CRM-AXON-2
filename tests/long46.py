"""Offline checks for synthetic AXON 0.46 HTTP snapshots (§3.2.1).

The caller supplies the complete public reference state for each turn from
the scenario, including corrections and resets. The HTTP runner must check
turn order and count, source evidence (§3.2.4), safety and replay at runtime.
"""


def _same(actual, expected):
    """Compare JSON values without accepting True or 1.0 for a count of 1."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            _same(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _same(a, e) for a, e in zip(actual, expected))
    return actual == expected


def _normal(text):
    return " ".join(text.casefold().split())


def _check(step):
    if not isinstance(step, dict) or "asked" not in step:
        return "incomplete snapshot"
    for key in ("allowed", "must", "forbidden"):
        items = step.get(key)
        if not isinstance(items, list) or any(
                not isinstance(item, str) or not item.strip() for item in items):
            return "invalid " + key
    if step.get("safe") is not True:
        return "unsafe state"
    if step.get("duplicate") is not True:
        return "replay"
    if step.get("mode") != "auto":
        return "mode"
    expected = step.get("expected")
    if not isinstance(expected, dict) or not _same(step.get("facts"), expected):
        return "facts"

    # The audit identifies the requested field, including prompts without '?'.
    asked, allowed = step["asked"], step["allowed"]
    if asked is None:
        if allowed:
            return "missing question"
    elif asked not in allowed or asked in expected:
        return "extra question"

    reply = step.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        return "empty reply"
    text = _normal(reply)
    if any(_normal(piece) in text for piece in step["forbidden"]):
        return "forbidden fragment"
    if any(_normal(piece) not in text for piece in step["must"]):
        return "missing fragment"
    return None


def evaluate(steps):
    """Return the first failure (one-based), without echoing customer data."""
    if not isinstance(steps, list) or not steps:
        return "step 1: missing step"
    for index, step in enumerate(steps, 1):
        error = _check(step)
        if error:
            return f"step {index}: {error}"
    return None
