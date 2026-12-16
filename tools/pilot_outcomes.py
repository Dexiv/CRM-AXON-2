"""Dialogue-level pilot outcomes. A correct offer is not a payment or a sale."""
from collections import Counter
from decimal import Decimal, InvalidOperation
import re


def _amount(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _spend(rows):
    """Attribute provider costs only when all calls in the slice have metering."""
    total = Decimal(0)
    for row in rows:
        for turn in row["turns"]:
            if "calls" not in turn:
                return None
            for call in turn["calls"]:
                amount = _amount(call.get("usd"))
                if amount is None:
                    return None
                total += amount
    return total


def _label(case, key):
    # Only compact metadata labels from the approved bank. Never use a
    # customer message, interpretation or provider response as an output key.
    label = case.get(key)
    if isinstance(label, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,23}", label):
        return label
    return "unlabelled"


def _section(rows, cases, repeats, total, complete):
    planned = len(cases) * repeats
    planned_turns = sum(len(case["turns"]) for case in cases) * repeats
    observed = sum(len(row["turns"]) for row in rows)
    skipped = max(0, planned_turns - observed)
    finished = sum(bool(row.get("finished")) for row in rows)
    errors = sum(bool(turn.get("errors")) for row in rows for turn in row["turns"])
    expected = {(case["id"], n): len(case["turns"]) for case in cases
                for n in range(1, repeats + 1) if "id" in case}
    keys = [(row.get("id"), row.get("repeat", 1)) for row in rows]
    # Equal row/turn totals can hide a duplicated run replacing a missing one.
    coverage = (planned > 0 and len(rows) == finished == planned and observed == planned_turns
                and len(expected) == planned and set(keys) == expected.keys()
                and all(len(row["turns"]) == expected[k] for row, k in zip(rows, keys)))
    complete = bool(complete and coverage)
    counts = Counter()
    for row, key in zip(rows, keys):
        turns = row["turns"]
        if (not row.get("passed") or not row.get("finished") or not turns
                or len(turns) != expected.get(key) or any(t.get("errors") for t in turns)):
            continue
        terminal = turns[-1].get("mode")
        if terminal not in ("auto", "waiting"):
            continue
        counts["passed"] += 1
        counts["passed_auto" if terminal == "auto" else "passed_expected_handoff"] += 1
        # The pilot grader already checked the amount, facts, currency, terms,
        # reply and mode. Recalculations within one successful run count once.
        if any(t.get("quote_kgs") is not None for t in turns):
            counts["passed_quote"] += 1

    def unit_cost(n):
        if not complete or total is None or not n:
            return None
        return str(round(total / n, 8))

    return {
        "complete": complete, "planned": planned, "attempted": len(rows), "finished": finished,
        "passed": counts["passed"], "failed": finished - counts["passed"],
        "passed_auto": counts["passed_auto"], "passed_expected_handoff": counts["passed_expected_handoff"],
        "passed_quote": counts["passed_quote"],
        "planned_turns": planned_turns, "observed_turns": observed, "skipped_turns": skipped,
        "error_turns": errors, "total_usd": str(total) if total is not None else None,
        "usd_per_scenario": unit_cost(planned), "usd_per_success": unit_cost(counts["passed"]),
        "usd_per_quote": unit_cost(counts["passed_quote"]),
    }


def summarize(rows, cases, repeats, *, total_usd, complete):
    """All spending, including failed attempts, is charged to the given run or slice.

    total_usd is the known spend on observed calls, including partial runs. Unit
    costs require full bank coverage. The quote count overlaps the terminal modes.
    """
    total = _amount(total_usd)
    overall = _section(rows, cases, repeats, total, complete)
    attributable = total is not None and _spend(rows) == total
    result = {"overall": overall}
    for key in ("language", "style"):
        sections = {}
        labels = {_label(case, key) for case in cases} if any(key in case for case in cases) else set()
        for label in sorted(labels):
            group = [case for case in cases if _label(case, key) == label]
            ids = {case["id"] for case in group if "id" in case}
            observed = [row for row in rows if row.get("id") in ids]
            subtotal = _spend(observed) if attributable and observed else None
            sections[label] = _section(observed, group, repeats, subtotal, overall["complete"])
        result["by_" + key] = sections
    return result
