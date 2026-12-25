"""Deterministic, read-only SYNTHETIC supply. No network or reservations.

lookup returns internal candidates. Hotel callers MUST additionally apply
campaigns.decide to those IDs before exposing any candidate to the guest.
"""
import re
from datetime import date
from decimal import Decimal

from architecture.profiles.validator import MAX_CHILDREN, guest_count_conflict, valid_value

from . import campaigns


def fixtures(code: str) -> dict:
    """Fresh copy of demonstration data in KGS. Never import real guest data."""
    if code == "hotel":
        def twin(label, terms, **price):
            return dict(category="Twin", adults=2, stock=1, stop_dates=["2027-03-15"],
                        label=label, terms=terms, **price)

        return {
            "rate-a": twin("Демо · Twin", "За номер за ночь, два взрослых", nightly="5000.00"),
            "ny-package": twin(
                "Демо · Новогодний пакет Twin", "За весь заезд для двух взрослых.",
                packages={"1": "12000.00", "2": "20000.00", "4": "32000.00"},
                package_terms={
                    "1": "Включены банкет и бранч.",
                    "2": "Включены банкет, бранч, обед и ужин 1 января.",
                    "4": "Включены банкет, бранч, обеды и ужины с 1 по 3 января.",
                },
            ),
            "retreat-pass": twin("Демо · Ретрит Twin", "За номер за ночь для участников",
                                 nightly="4000.00"),
        }
    if code == "sport":
        return {
            "yoga-class": dict(service="yoga", kind="class", session_id="slot-1", stock=4,
                               label="Демо · Йога", terms="Одно занятие на участника", unit="500.00"),
            "yoga-membership": dict(service="yoga", kind="membership", session_id=None, stock=8,
                                    label="Демо · Абонемент на йогу", terms="8 занятий на участника",
                                    unit="3000.00"),
        }
    raise ValueError("fixture_code")


def _require(ok, field):
    if not ok:
        raise ValueError(field)


def _date(value):
    _require(type(value) is str and len(value) == 10, "supply_date")
    parsed = date.fromisoformat(value)
    _require(parsed.isoformat() == value, "supply_date")
    return parsed


def _price(value):
    # At most 100 nights per quote. Leave two digits of headroom in NUMERIC(18, 2).
    _require(type(value) is str and re.fullmatch(r"(0|[1-9][0-9]{0,13})\.[0-9]{2}", value)
             and value != "0.00", "supply_price")


def _text(value, limit=256):
    return type(value) is str and 0 < len(value) <= limit and value == value.strip() and value.isprintable()


def _choices(profile, key):
    fields = profile.get("fields")
    _require(type(fields) is list, "profile_fields")
    matches = [f for f in fields if type(f) is dict and f.get("id") == key]
    _require(len(matches) == 1 and matches[0].get("type") == "choice", key)
    values = matches[0].get("values")
    _require(type(values) is list and all(_text(v) for v in values), key)
    return values


_COMMON = {"stock", "label", "terms"}
_HOTEL = _COMMON | {"category", "adults", "stop_dates"}
_SPORT = _COMMON | {"service", "kind", "session_id", "unit"}


def _translations(row):
    """Optional published copy, with no alternate source for amounts or stock."""
    translations = row["translations"]
    _require(type(translations) is dict and translations and translations.keys() <= {"ru", "ky", "en"},
             "translation_languages")
    expected = {"label", "terms"}
    if "package_terms" in row:
        expected.add("package_terms")
    for entry in translations.values():
        _require(type(entry) is dict and entry.keys() == expected, "translation_fields")
        _require(_text(entry["label"], 100) and _text(entry["terms"]), "translation_text")
        texts = [entry["label"], entry["terms"]]
        if "package_terms" in entry:
            terms = entry["package_terms"]
            _require(type(terms) is dict and type(row["package_terms"]) is dict and
                     terms.keys() == row["package_terms"].keys() and all(_text(t) for t in terms.values()),
                     "translation_packages")
            texts.extend(terms.values())
        _require(not any(c.isnumeric() for text in texts for c in text), "translation_number")


def _check_hotel(row, categories):
    _require(set(row) - _HOTEL - {"child_age_bands"} in ({"nightly"}, {"packages"}, {"packages", "package_terms"})
             and _HOTEL <= row.keys(), "hotel_fields")
    if "child_age_bands" in row:
        bands = row["child_age_bands"]
        _require(type(bands) is list and 1 <= len(bands) <= MAX_CHILDREN and all(
            type(band) is list and len(band) == 2 and all(type(n) is int for n in band)
            and 0 <= band[0] <= band[1] <= 17 for band in bands), "child_age_bands")
    _require(row["category"] in categories, "category")
    _require(type(row["adults"]) is int and 1 <= row["adults"] <= 12, "adults")
    stops = row["stop_dates"]
    _require(type(stops) is list and len(stops) <= 366 and
             len({_date(day) for day in stops}) == len(stops), "stop_dates")
    if "nightly" in row:
        _price(row["nightly"])
    else:
        prices = row["packages"]
        _require(type(prices) is dict and 1 <= len(prices) <= 100, "packages")
        for nights, amount in prices.items():
            _require(type(nights) is str and re.fullmatch(r"[1-9][0-9]?|100", nights), "nights")
            _price(amount)
        if "package_terms" in row:
            descriptions = row["package_terms"]
            _require(type(descriptions) is dict and descriptions.keys() == prices.keys()
                     and all(_text(text) for text in descriptions.values()), "package_terms")


def _check_catalog(profile, catalog):
    _require(type(profile) is dict and profile.get("currency") == "KGS", "fixture_currency")
    _require(type(catalog) is dict and 1 <= len(catalog) <= 100, "catalog")
    code = profile.get("adapter")
    if code == "exely":
        categories = _choices(profile, "category")
    elif code == "sport":
        services = _choices(profile, "service")
        kinds = _choices(profile, "kind")
    else:
        raise ValueError("fixture_code")
    for key, row in catalog.items():
        _require(type(key) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,95}", key), "rate_id")
        _require(type(row) is dict and _COMMON <= row.keys(), "rate")
        _require(type(row["stock"]) is int and 0 <= row["stock"] <= 10000, "stock")
        _require(_text(row["label"], 100) and _text(row["terms"]), "description")
        if "translations" in row:
            _translations(row)
            row = {k: v for k, v in row.items() if k != "translations"}
        if code == "exely":
            _check_hotel(row, categories)
        else:
            _require(set(row) == _SPORT, "sport_fields")
            _require(row["service"] in services and row["kind"] in kinds, "service")
            if row["kind"] == "class":
                _require(_text(row["session_id"], 64), "session_id")
            else:
                _require(row["kind"] == "membership" and row["session_id"] is None, "membership")
            _price(row["unit"])


def validate(profile: dict, policy: dict | None, catalog: dict) -> None:
    """Validate the synthetic catalog against the same profile revision as policy."""
    _check_catalog(profile, catalog)
    if profile["adapter"] == "sport":
        _require(policy is None, "sport_policy")
        return
    campaigns.validate(policy)
    expected = set(policy["regular_rates"])
    for rule in policy["campaigns"]:
        expected.update(rule["rates"])
    _require(expected == catalog.keys(), "catalog_rates")
    for rule in policy["campaigns"]:
        if rule["stay"] == "within":
            continue
        lengths = rule.get("nights", [(_date(rule["until"]) - _date(rule["from"])).days])
        _require(max(lengths) <= 100, "stay_dates")
        for key in rule["rates"]:
            prices = catalog[key].get("packages")
            if prices is not None:
                _require(all(str(n) in prices for n in lengths), "missing_package_price")


def _offer(row, amount, count):
    return {"total": format(Decimal(amount) * count, ".2f"),
            "label": row["label"], "terms": row["terms"]}


def _matches_children(ages, bands):
    """One inclusive interval per child in the quoted total. No inferred supplements."""
    if len(ages) != len(bands):
        return False
    remaining = list(bands)
    for age in sorted(ages):
        # Consume the earliest ending eligible interval, leaving wider ones for older children.
        slot = min((b for b in remaining if b[0] <= age <= b[1]), key=lambda b: b[1], default=None)
        if slot is None:
            return False
        remaining.remove(slot)
    return True


def supports_room_count(rooms):
    """The fixture prices one room for the whole party, with no room allocation."""
    return type(rooms) is int and rooms == 1


def lookup(profile: dict, catalog: dict, facts: dict, *, unavailable=None) -> dict[str, dict]:
    """Collect blocked matching rate IDs separately for policy checks, never as offers."""
    _check_catalog(profile, catalog)
    _require(type(facts) is dict, "facts")
    if profile["adapter"] == "sport":
        count = facts.get("participants")
        if type(count) is not int or not 1 <= count <= 8:
            return {}
        return {key: _offer(row, row["unit"], count) for key, row in catalog.items()
                if count <= row["stock"] and all(facts.get(k) == row[k]
                                                for k in ("service", "kind", "session_id"))}

    start, end = facts.get("check_in"), facts.get("check_out")
    nights = (_date(end) - _date(start)).days
    _require(1 <= nights <= 100, "stay_dates")
    children = facts.get("children_ages")
    field = next((f for f in profile["fields"] if f["id"] == "children_ages"), None)
    if (not field or not valid_value(field, children) or type(facts.get("adults")) is not int
            or not supports_room_count(facts.get("rooms"))
            or ("guest_count" in facts and type(facts["guest_count"]) is not int)
            or guest_count_conflict(facts)):
        return {}
    ages = [] if children == "none" else [int(age) for age in children.split(",")]
    result = {}
    for key, row in catalog.items():
        if (facts.get("category", row["category"]) != row["category"]
                or not _matches_children(ages, row.get("child_age_bands", []))
                or facts["adults"] != row["adults"]
                or ("packages" in row and str(nights) not in row["packages"])):
            continue
        if row["stock"] < facts["rooms"] or any(start <= day < end for day in row["stop_dates"]):
            if unavailable is not None:
                unavailable.add(key)
            continue
        if "nightly" in row:
            result[key] = _offer(row, row["nightly"], nights)
        else:
            result[key] = _offer(row, row["packages"][str(nights)], 1)
            if "package_terms" in row:
                result[key]["terms"] += " " + row["package_terms"][str(nights)]
    return result
