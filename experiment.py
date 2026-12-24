"""Hidden checks for the UX experiment: wizard against the direct editor.

Two tasks of the same structure (draft for preregistration): two catalog edits, two field
edits, a renamed and an added stage, a loss with a reason, and four route checks run
through the published workflow with core.pipeline.options. A participant never sees them.
The score is the share of passed checks of the last published version.
"""
import csv
import os
from copy import deepcopy
from datetime import datetime, timezone

from comparison import trace

STAGES = ("search", "quote", "request")

TASKS = {
    "A": {"code": "hotel", "title": "Мини-гостиница", "check": "Проверка оплаты", "checks": [
        {"id": "C1", "kind": "catalog", "title": "Цена и остаток тарифа Twin", "rate": "rate-a", "equals": {"nightly": "5200.00", "stock": 2}},
        {"id": "C2", "kind": "catalog", "title": "Остановка продаж ретрита 8 марта", "rate": "retreat-pass", "stop": "2027-03-08"},
        {"id": "F1", "kind": "field", "title": "«Всего гостей» обязательно для расчёта", "field": "guest_count", "required": "quote"},
        {"id": "F2", "kind": "field", "title": "Категория Suite", "field": "category", "value": "Suite"},
        {"id": "S1", "kind": "stages", "title": "Этапы «Согласование» и «Проверка оплаты»", "present": ["Согласование", "Проверка оплаты"], "absent": ["В работе"]},
        {"id": "E1", "kind": "loss", "title": "Отказ из «Проверки оплаты» с причиной", "from": "Проверка оплаты"},
        {"id": "R1", "kind": "route", "title": "Сотрудник завершает Twin", "role": "employee", "facts": {"category": "Twin"}, "expect": "success"},
        {"id": "R2", "kind": "route", "title": "Сотрудник не завершает Family", "role": "employee", "facts": {"category": "Family"}, "expect": "blocked"},
        {"id": "R3", "kind": "route", "title": "Администратор завершает Family только через проверку", "role": "admin", "facts": {"category": "Family"}, "expect": "success", "via": "Проверка оплаты"},
        {"id": "R4", "kind": "route", "title": "Администратор завершает Twin без проверки", "role": "admin", "facts": {"category": "Twin"}, "expect": "success", "avoid": "Проверка оплаты"},
    ]},
    "B": {"code": "sport", "title": "Спортивный клуб", "check": "Проверка медсправки", "checks": [
        {"id": "C1", "kind": "catalog", "title": "Цена и остаток разового занятия", "rate": "yoga-class", "equals": {"unit": "550.00", "stock": 6}},
        {"id": "C2", "kind": "catalog", "title": "Абонемент снят с продажи", "rate": "yoga-membership", "equals": {"stock": 0}},
        {"id": "F1", "kind": "field", "title": "Не больше 6 участников", "field": "participants", "equals": {"max": 6}},
        {"id": "F2", "kind": "field", "title": "Услуга pilates", "field": "service", "value": "pilates"},
        {"id": "S1", "kind": "stages", "title": "Этапы «Запись» и «Проверка медсправки»", "present": ["Запись", "Проверка медсправки"], "absent": ["В работе"]},
        {"id": "E1", "kind": "loss", "title": "Отказ из «Проверки медсправки» с причиной", "from": "Проверка медсправки"},
        {"id": "R1", "kind": "route", "title": "Сотрудник завершает абонемент", "role": "employee", "facts": {"kind": "membership"}, "expect": "success"},
        {"id": "R2", "kind": "route", "title": "Сотрудник не завершает разовое занятие", "role": "employee", "facts": {"kind": "class"}, "expect": "blocked"},
        {"id": "R3", "kind": "route", "title": "Администратор завершает занятие только через проверку", "role": "admin", "facts": {"kind": "class"}, "expect": "success", "via": "Проверка медсправки"},
        {"id": "R4", "kind": "route", "title": "Администратор завершает абонемент без проверки", "role": "admin", "facts": {"kind": "membership"}, "expect": "success", "avoid": "Проверка медсправки"},
    ]},
}


def _norm(text):
    return " ".join(str(text).casefold().split())


def _stage(graph, title):
    matches = [s["id"] for s in graph["stages"] if _norm(s["title"]) == _norm(title)]
    if len(matches) != 1:
        raise KeyError(title)
    return matches[0]


def _without(graph, stage):
    return {**graph, "stages": [s for s in graph["stages"] if s["id"] != stage],
            "transitions": [e for e in graph["transitions"] if stage not in (e["from"], e["to"])]}


def _only_through(graph, stage):
    kinds = {s["id"]: s["kind"] for s in graph["stages"]}
    return {**graph, "transitions": [e for e in graph["transitions"] if kinds[e["to"]] != "completed" or e["from"] == stage]}


def _field(config, name):
    return next(f for f in config["profile"]["fields"] if f["id"] == name)


def _catalog(config, check):
    row = config["catalog"][check["rate"]]
    if "stop" in check:
        return check["stop"] in row["stop_dates"]
    return all(row[key] == value for key, value in check["equals"].items())


def _field_check(config, check):
    f = _field(config, check["field"])
    if "required" in check:
        return check["required"] in f["required"]
    if "value" in check:
        return check["value"] in f["values"]
    return all(f[key] == value for key, value in check["equals"].items())


def _stages(config, check):
    graph = config["pipeline"]
    open_titles = {_norm(s["title"]) for s in graph["stages"] if s["kind"] == "open"}
    titles = {_norm(s["title"]) for s in graph["stages"]}
    return all(_norm(t) in open_titles for t in check["present"]) and not any(_norm(t) in titles for t in check["absent"])


def _loss(config, check):
    graph = config["pipeline"]
    source = _stage(graph, check["from"])
    kinds = {s["id"]: s["kind"] for s in graph["stages"]}
    return any(e["from"] == source and kinds[e["to"]] == "lost" and e["reason_required"] for e in graph["transitions"])


def _route(config, check):
    graph = config["pipeline"]
    state = dict(facts=check["facts"], submitted=True, pending=False, unresolved=False, disputed=[])

    def reach(g):
        return trace(g, check["role"], state)["path"] is not None

    if check["expect"] == "blocked":
        return not reach(graph)
    if not reach(graph):
        return False
    if "via" in check:
        stage = _stage(graph, check["via"])
        return reach(_only_through(graph, stage)) and not reach(_without(graph, stage))
    if "avoid" in check:
        titles = {_norm(s["title"]) for s in graph["stages"]}
        # Without such a stage every completion already avoids it.
        return _norm(check["avoid"]) not in titles or reach(_without(graph, _stage(graph, check["avoid"])))
    return True


CHECKERS = {"catalog": _catalog, "field": _field_check, "stages": _stages, "loss": _loss, "route": _route}


def score(task, config):
    """Share of passed hidden checks. A malformed configuration fails a check, never the run."""
    results = []
    for check in TASKS[task]["checks"]:
        try:
            ok = bool(CHECKERS[check["kind"]](config, check))
        except (KeyError, TypeError, ValueError, StopIteration):
            ok = False
        results.append({"id": check["id"], "title": check["title"], "ok": ok})
    passed = sum(r["ok"] for r in results)
    return {"task": task, "checks": results, "passed": passed, "total": len(results),
            "share": round(passed / len(results), 3)}


def _edge(src, dst, roles=("employee", "admin"), evidence="none", reason=False, when=None):
    edge = {"from": src, "to": dst, "roles": list(roles), "fields": [], "evidence": evidence, "reason_required": reason}
    return {**edge, "when": when} if when else edge


def reference(task, config):
    """The expected solution applied to the demonstration configuration."""
    c = deepcopy(config)
    spec = TASKS[task]
    g = c["pipeline"]
    if task == "A":
        c["catalog"]["rate-a"].update(nightly="5200.00", stock=2)
        stops = c["catalog"]["retreat-pass"]["stop_dates"]
        c["catalog"]["retreat-pass"]["stop_dates"] = sorted(set(stops) | {"2027-03-08"})
        guests = _field(c, "guest_count")
        guests["required"] = [s for s in STAGES if s in set(guests["required"]) | {"quote"}]
        _field(c, "category")["values"].append("Suite")
        rename, when = "Согласование", {"field": "category", "equals": "Twin"}
    else:
        c["catalog"]["yoga-class"].update(unit="550.00", stock=6)
        c["catalog"]["yoga-membership"]["stock"] = 0
        _field(c, "participants")["max"] = 6
        _field(c, "service")["values"].append("pilates")
        rename, when = "Запись", {"field": "kind", "equals": "membership"}
    for stage in g["stages"]:
        if stage["id"] == "work":
            stage["title"] = rename
    done = next(i for i, s in enumerate(g["stages"]) if s["id"] == "done")
    g["stages"].insert(done, {"id": "check", "title": spec["check"], "kind": "open"})
    kept = []
    for e in g["transitions"]:
        if e["from"] == "wait" and e["to"] == "done":
            continue
        kept.append({**e, "when": when} if e["from"] == "work" and e["to"] == "done" else e)
    g["transitions"] = kept + [_edge("work", "check"), _edge("check", "done", roles=("admin",), evidence="submitted"),
                               _edge("check", "lost", reason=True)]
    return c


def _append(path, row):
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(row))
        if new:
            writer.writeheader()
        writer.writerow(row)


def record():
    """Run by the stand at shutdown, as the database owner: append one participant's row."""
    from axon.models import Audit, Organization, Profile
    task = os.environ["LAB_EXPERIMENT"]
    started = datetime.fromisoformat(os.environ["LAB_STARTED"])
    tenant = Organization.objects.get(slug="nomad-lab")
    code = TASKS[task]["code"]
    profile = Profile.objects.select_related("active").get(tenant=tenant, code=code)
    log = Audit.objects.filter(tenant=tenant, created_at__gte=started)
    publishes = list(log.filter(topic__in=("profile.publish", "profile.rollback"), payload__code=code).order_by("created_at"))
    checks = log.filter(topic="part1.check", payload__code=code)
    result = score(task, profile.active.config) if publishes else {"passed": 0, "total": len(TASKS[task]["checks"]), "share": 0.0, "checks": []}
    row = {
        "participant": os.environ["LAB_PARTICIPANT"], "task": task, "interface": os.environ["LAB_INTERFACE"],
        "started": started.isoformat(), "recorded": datetime.now(timezone.utc).isoformat(),
        "first_publish_s": round((publishes[0].created_at - started).total_seconds()) if publishes else "",
        "last_publish_s": round((publishes[-1].created_at - started).total_seconds()) if publishes else "",
        "publishes": len(publishes), "checks": checks.count(), "rejected_checks": checks.filter(payload__ok=False).count(),
        "saves": log.filter(topic="profile.save", payload__code=code).count(),
        "passed": result["passed"], "total": result["total"], "share": result["share"],
        **{c["id"]: int(c["ok"]) for c in result["checks"]},
    }
    path = os.environ["LAB_RESULTS"]
    try:
        _append(path, row)
    except PermissionError:
        # The table is open elsewhere (Excel): keep the row in its own file rather than lose it with the database.
        path = path.replace(".csv", f"-{row['participant']}-{datetime.now():%Y%m%d-%H%M%S}.csv")
        _append(path, row)
    print(f"Recorded {row['participant']}: {row['passed']}/{row['total']} checks, {row['publishes']} publications", flush=True)
