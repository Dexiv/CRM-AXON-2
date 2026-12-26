"""Staff-only room-night planning summary, derived from one calendar evidence snapshot.

This is *not* occupancy, PMS, realized revenue or an estimate of future demand.
No unit/hold identifiers or booking details escape the aggregate.
"""
from datetime import date, datetime, timedelta

CODES = ("standard_twin", "standard_double", "comfort", "family")
FIELDS = ("total_units", "in_service_units", "out_of_service_units",
          "free_units", "held_units", "confirmed_units")
NAMES = ("gross", "supply", "out_of_service", "free", "held", "confirmed")


def period(arrival, departure):
    """Validate a half-open planning period (at most 30 hotel-local nights)."""
    if not all(type(s) is str and len(s) == 10 for s in (arrival, departure)):
        raise ValueError("date_iso")
    start, end = date.fromisoformat(arrival), date.fromisoformat(departure)
    if arrival != start.isoformat() or departure != end.isoformat():
        raise ValueError("date_iso")
    if not 1 <= (end - start).days <= 30:
        raise ValueError("period")
    return start, end


def _blank():
    return dict.fromkeys(NAMES, 0)


def _add(totals, counts):
    for key in NAMES:
        totals[key] += counts[key]


def _row_counts(row):
    vals = [row.get(f) for f in FIELDS]
    if any(type(n) is not int or n < 0 for n in vals):
        raise ValueError("counts")
    counts = dict(zip(NAMES, vals))
    if (counts["gross"] != counts["supply"] + counts["out_of_service"]
            or counts["supply"] != counts["free"] + counts["held"] + counts["confirmed"]):
        raise ValueError("partition")
    return counts


def _ratios(counts):
    supply = counts["supply"]
    return {
        "confirmed_ratio": counts["confirmed"] / supply if supply else None,
        "blocked_ratio": (counts["confirmed"] + counts["held"]) / supply if supply else None,
    }


def aggregate(evidence, *, arrival, departure):
    """Refuse partial/ambiguous evidence instead of treating missing supply as zero.

    Each row is one physical room for one night. Active held and confirmed consume
    in-service room nights in disjoint partitions; cancelled/expired rows are not
    supply and must not be counted. Revenue/check-ins are intentionally unknown.
    """
    start, end = period(arrival, departure)
    nights = (end - start).days
    evidence = evidence if isinstance(evidence, dict) else {}
    source = "local_demo" if evidence.get("source") == "local_demo" else "none"
    base = {
        "source": source, "status": "unknown", "reason": "no_source",
        "arrival": arrival, "departure": departure, "nights": nights,
        "checked_at": None, "horizon": None,
        "counts": None, "confirmed_ratio": None, "blocked_ratio": None,
        "actual_occupancy_rate": None, "revenue": None, "days": [], "categories": [],
    }
    if source != "local_demo":
        return base
    if evidence.get("status") == "unknown":
        allowed = {"no_source", "outside_horizon", "source_invalid", "source_limit"}
        reason = evidence.get("reason")
        return {**base, "reason": reason if isinstance(reason, str) and reason in allowed else "incomplete_evidence"}
    try:
        if (evidence.get("status") != "known"
                or evidence.get("arrival") != arrival or evidence.get("departure") != departure):
            raise ValueError("snapshot")
        stamp = evidence["checked_at"]
        if not isinstance(stamp, str) or not datetime.fromisoformat(stamp).tzinfo:
            raise ValueError("checked_at")
        horizon = evidence["horizon"]
        source_start, source_end = date.fromisoformat(horizon["start"]), date.fromisoformat(horizon["end"])
        if not source_start <= start < end <= source_end:
            raise ValueError("horizon")
        rows = evidence["days"]
        if not isinstance(rows, list) or len(rows) != nights:
            raise ValueError("days")
        totals = _blank()
        by_category = {code: _blank() for code in CODES}
        daily = []
        for index, row in enumerate(rows):
            expected = (start + timedelta(days=index)).isoformat()
            if row["date"] != expected or not isinstance(row["categories"], list):
                raise ValueError("date")
            cats = row["categories"]
            if len(cats) != len(CODES) or {c["code"] for c in cats} != set(CODES):
                raise ValueError("categories")
            day = _blank()
            for cat in cats:
                counts = _row_counts(cat)
                _add(day, counts)
                _add(by_category[cat["code"]], counts)
            _add(totals, day)
            daily.append({"date": expected, "counts": day, **_ratios(day)})
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return {**base, "reason": "incomplete_evidence"}
    return {**base, "status": "known", "reason": "checked", "counts": totals,
            "checked_at": stamp, "horizon": {"start": source_start.isoformat(), "end": source_end.isoformat()},
            **_ratios(totals), "days": daily,
            "categories": [{"code": code, "counts": counts, **_ratios(counts)}
                           for code, counts in by_category.items()]}


