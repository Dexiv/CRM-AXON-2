"""Server-side selection among *already available* hotel rates.

Rule dates and staff-verified entitlements are local to one property's
trusted server context. Nothing in a message can grant an entitlement.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
import re


@dataclass(frozen=True, slots=True)
class Decision:
    rates: tuple[str, ...]
    reason: str
    campaigns: tuple[str, ...]


_KEYS = {"id", "from", "until", "mode", "stay", "sales_from", "sales_until",
         "rates", "entitlement", "enabled"}
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,95}")


def _require(ok, path):
    if not ok:
        raise ValueError(path)


def _identifier(value, path):
    _require(type(value) is str and _ID.fullmatch(value), path)


def _day(value, path):
    _require(type(value) is str and len(value) == 10, path)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError(path) from None
    _require(parsed.isoformat() == value, path)
    return parsed


def _rates(values, path, minimum=1):
    _require(type(values) is list and minimum <= len(values) <= 100, path)
    for value in values:
        _identifier(value, path)
    _require(len(set(values)) == len(values), path + ".duplicate")
    return set(values)


def _overlaps(start, end, rule):
    # ISO dates at local midnight; checkout does not occupy a night.
    return start < rule["until"] and rule["from"] < end


def validate(config: dict) -> None:
    """Closed schema. Reject configuration errors before publication and use."""
    _require(type(config) is dict and set(config) == {"version", "regular_rates", "campaigns"},
             "campaign_policy")
    _require(type(config["version"]) is int and config["version"] == 1, "version")
    assigned = _rates(config["regular_rates"], "regular_rates", minimum=0)
    rules = config["campaigns"]
    _require(type(rules) is list and len(rules) <= 100, "campaigns")
    seen = set()
    active = []
    for index, rule in enumerate(rules):
        path = f"campaigns[{index}]"
        _require(type(rule) is dict, path)
        expected = _KEYS | {"nights"} if rule.get("stay") == "arrive" else _KEYS
        _require(set(rule) == expected, path + ".keys")
        _identifier(rule["id"], path + ".id")
        _require(rule["id"] not in seen, path + ".duplicate_id")
        seen.add(rule["id"])
        _require(type(rule["enabled"]) is bool, path + ".enabled")
        _require(rule["mode"] in ("exclusive", "parallel"), path + ".mode")
        _require(rule["stay"] in ("exact", "within", "arrive"), path + ".stay")
        if rule["entitlement"] is not None:
            _identifier(rule["entitlement"], path + ".entitlement")
        rates = _rates(rule["rates"], path + ".rates")
        # Disabled campaigns keep their rates private. A protected rate can
        # never silently fall back to the regular inventory.
        _require(assigned.isdisjoint(rates), path + ".rate_reused")
        assigned.update(rates)
        start, end, first, last = (
            _day(rule[key], path + "." + key)
            for key in ("from", "until", "sales_from", "sales_until")
        )
        _require(start < end, path + ".dates")
        _require(first < last and first < end, path + ".sales")
        if rule["stay"] in ("exact", "arrive"):
            _require(first <= start, path + ".sales_from")
        if rule["stay"] == "arrive":
            nights = rule["nights"]
            _require(type(nights) is list and 1 <= len(nights) <= 100 and
                     all(type(n) is int and 1 <= n <= (end - start).days for n in nights)
                     and len(nights) == len(set(nights)), path + ".nights")
        if rule["enabled"]:
            for other in active:
                if "exclusive" in (rule["mode"], other["mode"]):
                    _require(not _overlaps(rule["from"], rule["until"], other),
                             path + ".conflict")
            active.append(rule)


def _matches(rule, arrival, departure, nights):
    if rule["stay"] == "exact":
        return rule["from"] == arrival and rule["until"] == departure
    if rule["stay"] == "arrive":
        return rule["from"] == arrival and nights in rule["nights"]
    return rule["from"] <= arrival and departure <= rule["until"]


def decide(config: dict, *, check_in: str, check_out: str, as_of: str,
           rate_ids: Iterable[str], entitlements: frozenset[str] = frozenset()) -> Decision:
    """Filter rate identifiers without creating inventory or changing prices.

    Call before presenting an offer and again at acceptance with fresh,
    server-verified inputs. Never send rejection diagnostics to a guest.
    """
    validate(config)
    arrival = _day(check_in, "check_in")
    departure = _day(check_out, "check_out")
    _require(_day(as_of, "as_of") <= arrival < departure, "stay_dates")
    _require(isinstance(entitlements, frozenset), "entitlements")
    for key in entitlements:
        _identifier(key, "entitlements")
    _require(isinstance(rate_ids, Iterable) and not isinstance(rate_ids, (str, bytes, dict)),
             "rate_ids")
    supplied = {}
    for rate in rate_ids:
        _identifier(rate, "rate_ids")
        supplied[rate] = None

    hits = [r for r in config["campaigns"]
            if r["enabled"] and _overlaps(check_in, check_out, r)]
    exclusive = [r for r in hits if r["mode"] == "exclusive"]
    ids = tuple(sorted(r["id"] for r in hits))
    if len(exclusive) > 1:
        return Decision((), "campaign_conflict", ids)

    # A blackout is a stay restriction independent of package sale dates.
    # A sold-out or expired package must not let regular rates through.
    permitted = set() if exclusive else set(config["regular_rates"])
    blocked = False
    for rule in exclusive or hits:
        if not _matches(rule, check_in, check_out, (departure - arrival).days):
            if exclusive:
                return Decision((), "package_dates", ids)
            continue
        if not rule["sales_from"] <= as_of < rule["sales_until"]:
            if exclusive:
                return Decision((), "sales_closed", ids)
            continue
        if rule["entitlement"] is not None and rule["entitlement"] not in entitlements:
            blocked |= not supplied.keys().isdisjoint(rule["rates"])
            continue
        permitted.update(rule["rates"])
    selected = tuple(rate for rate in supplied if rate in permitted)
    reason = "ok" if selected else ("eligibility_required" if blocked else "no_matching_rate")
    return Decision(selected, reason, ids)
