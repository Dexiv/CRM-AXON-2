"""Read-only contract for a trusted, complete room-availability export.

There is no network client or supplier write operation here. Only an operator can
configure the local directory. The caller supplies an authenticated tenant, never
a path from an HTTP parameter. Missing, stale, foreign or invalid data is *unknown*.
See part1/docs/availability-integration.md for the schema and producer requirements.
"""
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import stat
from uuid import UUID

from django.conf import settings
from django.utils import timezone

MAX_BYTES = 1_048_576
MAX_UNITS = 500
MAX_INTERVALS = 10_000
MAX_AGE_SECONDS = 300
MAX_FUTURE_SKEW_SECONDS = 30
MAX_COVERAGE_DAYS = 366
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}\Z")
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})\Z")


def _require(value):
    if not value:
        raise ValueError("invalid inventory snapshot")


def _pairs(pairs):
    d = {}
    for k, v in pairs:
        _require(k not in d)
        d[k] = v
    return d


def _date(value):
    _require(type(value) is str and len(value) == 10)
    d = date.fromisoformat(value)
    _require(d.isoformat() == value)
    return d


def _time(value):
    _require(type(value) is str and STAMP.fullmatch(value))
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _keys(value, expected):
    _require(type(value) is dict and set(value) == set(expected))


def _cap(value):
    _require(type(value) is int and 1 <= value <= 8)
    return value


def _parse(data, tenant_id, labels):
    doc = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
    _keys(doc, ("version", "tenant_id", "as_of", "complete", "horizon", "catalog", "units"))
    _require(type(doc["version"]) is int and doc["version"] == 1 and doc["complete"] is True)
    _require(doc["tenant_id"] == str(tenant_id))
    stamp = _time(doc["as_of"])
    _keys(doc["horizon"], ("start", "end"))
    first, last = (_date(doc["horizon"][key]) for key in ("start", "end"))
    _require(1 <= (last - first).days <= MAX_COVERAGE_DAYS)
    catalog = {}
    _require(type(doc["catalog"]) is list and 1 <= len(doc["catalog"]) <= len(labels))
    for row in doc["catalog"]:
        _keys(row, ("code", "capacity"))
        code = row["code"]
        _require(type(code) is str and code in labels and code not in catalog)
        catalog[code] = _cap(row["capacity"])
    rows = doc["units"]
    _require(type(rows) is list and len(rows) <= MAX_UNITS)
    codes, units, interval_count = set(), [], 0
    for row in rows:
        _keys(row, ("code", "category", "capacity", "in_service", "busy"))
        code, cat, capacity = row["code"], row["category"], _cap(row["capacity"])
        _require(type(code) is str and CODE.fullmatch(code) and code not in codes)
        codes.add(code)
        _require(type(cat) is str and cat in catalog and capacity <= catalog[cat])
        _require(type(row["in_service"]) is bool and type(row["busy"]) is list)
        interval_count += len(row["busy"])
        _require(interval_count <= MAX_INTERVALS)
        busy = []
        for pair in row["busy"]:
            _require(type(pair) is list and len(pair) == 2)
            a, b = map(_date, pair)
            _require(a < b)
            # Overlapping/upstream maintenance windows are a union, not a second allocation.
            busy.append((a, b))
        units.append((cat, capacity, row["in_service"], busy))
    return stamp, first, last, catalog, units


def _file(folder, tenant_id):
    folder = Path(folder)
    _require(folder.is_absolute() and not str(folder).startswith(("//", chr(92) * 2)))
    # The producer/root is an operator-controlled *local* path mounted read-only in the app.
    # No user string or slug enters the path; the canonical UUID is derived by the server.
    _require(str(UUID(str(tenant_id))) == str(tenant_id))
    path = folder / (str(tenant_id) + ".json")
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and not path.is_symlink() and
             not (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)) and
             info.st_size <= MAX_BYTES)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as f:
        opened = os.fstat(f.fileno())
        _require(stat.S_ISREG(opened.st_mode) and opened.st_size <= MAX_BYTES)
        payload = f.read(MAX_BYTES + 1)
    _require(len(payload) <= MAX_BYTES)
    return payload


def lookup_if_configured(tenant, start, end, guests, category, now):
    """Return None only when not configured; otherwise use no fallback to invented dates."""
    folder = getattr(settings, "AXON_INVENTORY_SNAPSHOT_DIR", "")
    if settings.LOCAL or not folder or not tenant.enabled:
        return None
    from .inventory import CATEGORIES  # avoid a cycle with lookup's optional provider
    base = {"source": "pms_snapshot", "status": "unknown", "reason": "source_invalid",
            "checked_at": now.isoformat(), "data_as_of": None, "arrival": start.isoformat(),
            "departure": end.isoformat(), "guests": guests, "categories": [], "horizon": None}
    try:
        payload = _file(folder, tenant.pk)
        stamp, first, last, catalog, units = _parse(payload, tenant.pk, CATEGORIES)
    except FileNotFoundError:
        return {**base, "source": "none", "reason": "no_source"}
    except OSError:
        return {**base, "reason": "source_unavailable"}
    except (ValueError, TypeError, OverflowError, RecursionError):
        return base
    age = (now - stamp).total_seconds()
    if age < -MAX_FUTURE_SKEW_SECONDS:
        return base
    base["data_as_of"] = stamp.isoformat()
    base["horizon"] = {"start": first.isoformat(), "end": last.isoformat()}
    if age > MAX_AGE_SECONDS:
        return {**base, "reason": "source_stale"}
    if not max(first, timezone.localdate(now)) <= start < end <= last:
        return {**base, "reason": "outside_horizon"}
    if category is not None and category not in catalog:
        return {**base, "reason": "no_coverage"}
    categories = [category] if category is not None else sorted(catalog)
    counts = dict.fromkeys(categories, 0)
    for cat, cap, working, busy in units:
        if cat in counts and working and cap >= guests and not any(a < end and b > start for a, b in busy):
            counts[cat] += 1
    rows = [{"code": code, "label": CATEGORIES[code], "capacity": catalog[code],
             "available_units": counts[code]} for code in categories]
    available = any(counts.values())
    reason = "checked" if available else ("capacity" if all(catalog[c] < guests for c in categories) else "no_units")
    return {**base, "status": "available" if available else "unavailable", "reason": reason, "categories": rows}
