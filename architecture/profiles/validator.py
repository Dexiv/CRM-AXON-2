"""Executable publication rules for schema 1. Python 3.11+, no network access."""
from __future__ import annotations

import json
from hashlib import sha256
import re
from datetime import date, datetime
from pathlib import Path

MAX_BYTES = 262144
ID = re.compile(r"[a-z][a-z0-9_]{0,47}")
LABEL = re.compile(r"[\w ,().№'–-]{1,80}")
OPS = {"search", "quote", "request", "status", "handoff"}
PREREQUISITES = {"search", "quote", "request"}
TYPES = {
    "text": {"max_length"}, "number": {"min", "max"}, "date": set(),
    "datetime": set(), "boolean": set(), "choice": {"values"},
}
# Server-owned adapter contracts. Profile settings may only narrow the limits.
CONTRACTS = {
    "exely": {"check_in": "date", "check_out": "date", "adults": "number",
              "children_ages": "text", "rooms": "number", "category": "choice"},
    "sport": {"service": "choice", "kind": "choice", "session_id": "text",
              "participants": "number"},
}
LIMITS = {"adults": 12, "rooms": 6, "participants": 8, "guest_count": 20}
MAX_CHILDREN = 8
LENGTHS = {"children_ages": 23, "session_id": 64, "contact": 100}


def require(ok, where):
    if not ok:
        raise ValueError(where)


def keys(obj, expected, path):
    require(type(obj) is dict and obj.keys() == set(expected), path + ": неверный набор ключей")


def string(value, pattern, path):
    require(type(value) is str and value.strip() and pattern.fullmatch(value), path)


def distinct(items, permitted, path):
    require(type(items) is list and all(type(i) is str and i in permitted for i in items)
            and len(set(items)) == len(items), path)


def unique_object(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "Повтор ключа JSON")
    return result


def load_profile(path):
    """Only local trusted paths. User uploads must be passed as bytes to parse_profile."""
    with Path(path).open("rb") as stream:
        return parse_profile(stream.read(MAX_BYTES + 1))


def parse_profile(raw: bytes):
    require(type(raw) is bytes and len(raw) <= MAX_BYTES, "Размер профиля")
    try:
        profile = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise ValueError("Некорректный JSON, кодировка или повтор ключа") from None
    validate(profile)
    return profile


def fingerprint(profile):
    """Canonical digest for internal version comparisons, not an authorization token."""
    validate(profile)
    raw = json.dumps(profile, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def validate(profile):
    keys(profile, ("schema_version", "id", "title", "adapter", "currency", "language",
                   "timezone", "hours", "handoff", "discounts", "fields", "stages",
                   "transitions"), "Профиль")
    require(type(profile["schema_version"]) is int and profile["schema_version"] == 1,
            "Версия формата")
    string(profile["id"], ID, "id")
    string(profile["title"], LABEL, "title")
    adapter = profile["adapter"]
    require(type(adapter) is str and adapter in CONTRACTS, "Адаптер")
    require(profile["currency"] == "KGS" and profile["language"] == "ru"
            and profile["timezone"] == "Asia/Bishkek", "Локаль пилота")
    require(profile["handoff"] in ("sales", "front_desk"), "Очередь передачи")
    require(profile["discounts"] == "disabled", "Локальные скидки запрещены")
    hours = profile["hours"]
    keys(hours, ("open", "close"), "hours")
    for val in hours.values():
        string(val, re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"), "Время в формате ЧЧ:ММ")
    require(hours["open"] < hours["close"], "Смена в пределах дня")
    validate_fields(profile["fields"], adapter)
    validate_flow(profile["stages"], profile["transitions"])


def validate_fields(fields, adapter):
    require(type(fields) is list and 1 <= len(fields) <= 100, "От 1 до 100 полей")
    contract = dict(CONTRACTS[adapter], contact="text")
    # Earlier published hotel profiles remain valid without this optional field.
    optional = {"guest_count": "number"} if adapter == "exely" else {}
    seen = set()
    for i, f in enumerate(fields):
        path = f"fields[{i}]"
        require(type(f) is dict and type(f.get("type")) is str and f["type"] in TYPES, path)
        kind = f["type"]
        keys(f, {"id", "title", "type", "required"} | TYPES[kind], path)
        name = f["id"]
        string(name, ID, path + ".id")
        string(f["title"], LABEL, path + ".title")
        require(name not in seen, path + ": повтор поля")
        seen.add(name)
        require(contract.get(name) == kind or optional.get(name) == kind
                or name.startswith("custom_"), path + ": контракт")
        distinct(f["required"], PREREQUISITES, path + ".required")
        needed = set()
        if name in contract and name not in ("category", "session_id"):
            needed = {"request"} if name == "contact" else PREREQUISITES
        require(needed <= set(f["required"]), path + ": ослаблены условия адаптера")
        if kind == "text":
            require(type(f["max_length"]) is int and 1 <= f["max_length"] <= 8000, path)
            if name in LENGTHS:
                require(f["max_length"] == LENGTHS[name], path + ": длина по контракту")
        elif kind == "number":
            require(type(f["min"]) is int and type(f["max"]) is int
                    and -10**9 <= f["min"] <= f["max"] <= 10**9, path)
            if name in LIMITS:
                require(1 <= f["min"] <= f["max"] <= LIMITS[name], path + ": диапазон")
        elif kind == "choice":
            values = f["values"]
            require(type(values) is list and 1 <= len(values) <= 100, path)
            for value in values:
                string(value, LABEL, path + ".values")
            require(len({v.casefold() for v in values}) == len(values), path + ": повтор")
            if name == "kind":
                require(set(values) <= {"class", "membership"}, path + ": вид услуги")
    require(contract.keys() <= seen, "Отсутствует поле адаптера")


def validate_flow(stages, transitions):
    """One deterministic prefix of enquiry stages, then offer and request."""
    require(type(stages) is list and 3 <= len(stages) <= 32, "Этапы")
    ops = {}
    for i, stage in enumerate(stages):
        path = f"stages[{i}]"
        keys(stage, ("id", "title", "operations"), path)
        key = stage["id"]
        string(key, ID, path + ".id")
        string(stage["title"], LABEL, path + ".title")
        distinct(stage["operations"], OPS, path + ".operations")
        require(key not in ops and "handoff" in stage["operations"], path)
        ops[key] = set(stage["operations"])
    require({"intake", "offered", "requested"} <= ops.keys(), "Опорные этапы")
    require(ops["offered"] == {"request", "handoff"}
            and ops["requested"] == {"status", "handoff"}, "Операции после предложения")
    require(type(transitions) is list and len(transitions) <= 64, "Переходы")
    edges = {}
    for i, t in enumerate(transitions):
        path = f"transitions[{i}]"
        keys(t, ("from", "event", "to"), path)
        for k in t:
            string(t[k], ID, path + "." + k)
        pair = (t["from"], t["event"])
        require(pair not in edges and t["from"] in ops and t["to"] in ops, path)
        edges[pair] = t["to"]
    require(edges.pop(("offered", "request_saved"), None) == "requested"
            and edges.pop(("offered", "facts_changed"), None) == "intake",
            "Переходы предложения")
    node, seen = "intake", set()
    while node != "offered":
        require(node not in seen and node != "requested", "Цикл или обход предложения")
        seen.add(node)
        require(ops[node] <= {"search", "quote", "handoff"}, "Действие до предложения")
        if "quote" in ops[node]:
            require(edges.pop((node, "offer_verified"), None) == "offered",
                    "Недостижимо предложение")
            node = "offered"
        else:
            node = edges.pop((node, "details_complete"), None)
            require(node in ops and node != "offered", "Нужен следующий этап уточнения")
    require(not edges and seen == ops.keys() - {"offered", "requested"}
            and any("search" in ops[k] for k in seen), "Лишний переход, изолированный этап или нет поиска")


def valid_value(f, value):
    kind = f["type"]
    if kind == "boolean":
        return type(value) is bool
    if kind == "number":
        return type(value) is int and f["min"] <= value <= f["max"]
    if type(value) is not str or not value.strip():
        return False
    if kind == "text":
        if len(value) > f["max_length"] or not value.isprintable():
            return False
        if f["id"] == "children_ages":
            ages = value.split(",")
            return value == "none" or (len(ages) <= MAX_CHILDREN
                                       and all(re.fullmatch(r"[0-9]|1[0-7]", age) for age in ages))
        if f["id"] == "session_id":
            return bool(re.fullmatch(r"[-a-zA-Z0-9_.:]+", value))
        return True
    if kind == "choice":
        return value in f["values"]
    try:
        if kind == "date":
            return date.fromisoformat(value).isoformat() == value
        return bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})", value)
                    and datetime.fromisoformat(value).tzinfo)
    except ValueError:
        return False


def guest_count_conflict(facts, specs=None):
    """Is a declared total impossible for every completion of these validated facts?"""
    if "guest_count" not in facts:
        return False
    if "adults" in facts:
        low = high = facts["adults"]
    elif specs is not None:
        low, high = specs["adults"]["min"], specs["adults"]["max"]
    else:
        low, high = 1, LIMITS["adults"]
    # Absence must be explicit. Bounds never fill in a missing component.
    if "children_ages" in facts:
        ages = facts["children_ages"]
        children = 0 if ages == "none" else 1 + ages.count(",")
        low += children
        high += children
    else:
        high += MAX_CHILDREN
    return not low <= facts["guest_count"] <= high


def allowed(profile, stage, facts):
    """Candidate operations only. The server must additionally authorize each call."""
    validate(profile)
    current = next((s for s in profile["stages"] if s["id"] == stage), None)
    require(current is not None, "Этап не существует")
    fields = {f["id"]: f for f in profile["fields"]}
    require(type(facts) is dict and facts.keys() <= fields.keys(), "Неизвестные поля")
    bad = {k for k, v in facts.items() if not valid_value(fields[k], v)}
    result = set(current["operations"])
    if bad or guest_count_conflict(facts, fields) or ("check_in" in facts and "check_out" in facts
               and facts["check_in"] >= facts["check_out"]):
        return result - PREREQUISITES
    for name, field in fields.items():
        if name not in facts:
            result.difference_update(field["required"])
    if facts.get("kind") == "class" and "session_id" not in facts:
        result.difference_update({"quote", "request"})
    if facts.get("kind") == "membership" and "session_id" in facts:
        result.difference_update(PREREQUISITES)
    return result


if __name__ == "__main__":
    import sys
    for filename in sys.argv[1:]:
        print(load_profile(filename)["id"], "OK")

