"""Transition diagnostics for model pilots. Never use a provider's script as an oracle.

Only counts are retained. A wrong state is graded on every turn by the pilot,
but it can become a memory failure only once, when a previously correct fact changes.
"""
from collections import Counter

from axon.core.common import digest


# The units differ. Publish the denominator names with the results, including
# zero-opportunity metrics, so an empty sample is never presented as 0% errors.
DENOMINATORS = {
    "context_loss": "retainable_fields",
    "dropped": "retainable_fields",
    "overwritten": "retainable_fields",
    "missed_correction": "corrections",
    "wrong_correction": "corrections",
    "uncleared": "required_removals",
    "new_field_error": "required_additions",
    "unexpected_field_turn": "diagnosed_turns",
    "extra_question": "questions",
    "asked_known": "questions",
    "repeated_question": "questions",
    "missing_question": "expected_question_turns",
    "unexpected_handoff": "expected_auto_turns",
    "missed_handoff": "expected_handoffs",
    "wrong_handoff_reason": "matched_handoffs",
}


def diagnose(expected, actual, previous, previous_expected):
    """Compare independent annotations and actual CRM states, not extraction traces."""
    counts = Counter(diagnosed_turns=1)
    target, fields = expected["facts"], actual["fields"]
    for key, value in target.items():
        # JSON equality distinguishes false, 0 and "0". Key presence matters too.
        correct = key in fields and digest(fields[key]) == digest(value)
        if key not in previous_expected:
            counts["required_additions"] += 1
            if not correct:
                counts["new_field_error"] += 1
            continue
        old = digest(previous_expected[key])
        if old != digest(value):
            counts["corrections"] += 1
            if not correct:
                missed = key not in fields or old == digest(fields[key])
                counts["missed_correction" if missed else "wrong_correction"] += 1
        elif key in previous and old == digest(previous[key]):
            counts["retainable_fields"] += 1
            if not correct:
                counts["context_loss"] += 1
                counts["overwritten" if key in fields else "dropped"] += 1
        elif not correct:
            counts["persisting_field_errors"] += 1

    # Explicit withdrawals and invalidated dependents both require absence.
    removals = previous_expected.keys() - target.keys()
    counts["required_removals"] = len(removals)
    counts["uncleared"] = len(removals & fields.keys())
    if fields.keys() - target.keys() - previous_expected.keys() - previous.keys():
        counts["unexpected_field_turn"] = 1

    asked = actual.get("asked")
    if expected["ask"]:
        counts["expected_question_turns"] = 1
        if actual.get("deferred_question"):
            counts["deferred_question"] = 1
        elif not asked:
            counts["missing_question"] = 1
    if asked:
        counts["questions"] = 1
        if asked not in expected["ask"]:
            counts["extra_question"] = 1
            if asked in target:
                counts["asked_known"] = 1

    if expected["mode"] == "waiting":
        counts["expected_handoffs"] = 1
        if actual["mode"] != "waiting":
            counts["missed_handoff"] = 1
        else:
            counts["matched_handoffs"] = 1
            if actual.get("reason") != expected.get("handoff_reason", "model_handoff"):
                counts["wrong_handoff_reason"] = 1
    else:
        counts["expected_auto_turns"] = 1
        if actual["mode"] == "waiting":
            counts["unexpected_handoff"] = 1
    return dict(+counts)


def _summarize(rows, cases, repeats):
    planned = sum(len(case["turns"]) for case in cases) * repeats
    observed = 0
    counts = Counter()
    for row in rows:
        seen = set()
        for turn in row["turns"]:
            observed += 1
            diagnostic = turn.get("diagnostics")
            if not diagnostic:
                continue  # Legacy results cannot be scored without the prior state.
            counts.update(diagnostic)
            # A repeat after an interruption or an invalidation may be necessary.
            # Count it descriptively, without changing the pass/fail decision.
            asked = turn.get("asked")
            if asked:
                if asked in seen:
                    counts["repeated_question"] += 1
                seen.add(asked)
    rates = {}
    for metric, unit in DENOMINATORS.items():
        rates[metric] = round(counts[metric] / counts[unit], 6) if counts[unit] else None
    return {
        "coverage": {"planned_turns": planned, "observed_turns": observed,
                     "skipped_turns": planned - observed, "diagnosed_turns": counts["diagnosed_turns"]},
        "counts": {key: counts[key] for key in sorted(DENOMINATORS.keys() | set(DENOMINATORS.values())
                                                     | {"persisting_field_errors"}
                                                     | ({"deferred_question"} & counts.keys()))},
        "rates": rates,
    }


def summarize(rows, cases, repeats):
    """Micro-averages over observed opportunities, with per-profile coverage."""
    profiles = sorted({case["profile"] for case in cases})
    return {
        "denominators": dict(DENOMINATORS),
        "overall": _summarize(rows, cases, repeats),
        "by_profile": {name: _summarize([row for row in rows if row["profile"] == name],
                                        [case for case in cases if case["profile"] == name], repeats)
                       for name in profiles},
    }
