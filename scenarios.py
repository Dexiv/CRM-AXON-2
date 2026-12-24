"""Required route scenarios of a profile.

A scenario is a fixed submission state (role, public facts, flags) with the outcome the
administrator expects: the case can reach completion, or it must stay blocked. The set
is versioned in the tenant's append-only audit log, so its history is kept and it is
isolated by the same row level security as the rest of the tenant's data.
"""
from architecture.profiles.validator import require
from comparison import compare, snapshot

EXPECT = ("success", "blocked")
META = ("name", "expect", "required")
STATE = ("facts", "submitted", "pending", "unresolved", "disputed")
LIMIT = 64
TOPIC = "part1.scenarios"
NOTE = "part1.publish_note"


def default_set(code):
    """The five examples the stand used before scenarios became editable."""
    facts = {"category": "Twin"} if code == "hotel" else {"kind": "class"}
    base = dict(facts=facts, submitted=True, pending=False, unresolved=False, disputed=[], required=True)
    return [
        dict(base, name="Сотрудник · подтверждено", role="employee", expect="success"),
        dict(base, name="Администратор · подтверждено", role="admin", expect="success"),
        dict(base, name="Нет подтверждения", role="employee", submitted=False, expect="blocked"),
        dict(base, name="Сообщение в обработке", role="employee", pending=True, expect="blocked"),
        dict(base, name="Операция не завершена", role="employee", unresolved=True, expect="blocked"),
    ]


def _name(value, path):
    require(type(value) is str and 1 <= len(value) <= 80 and value == value.strip()
            and value.isprintable(), path + ".name")
    return " ".join(value.casefold().split())


def check_set(scenarios, profile, valid):
    """Validate a whole set against the public inputs of a profile. Returns a clean copy."""
    require(type(scenarios) is list and 1 <= len(scenarios) <= LIMIT, "scenarios")
    seen, result = set(), []
    for i, item in enumerate(scenarios):
        path = f"scenarios[{i}]"
        require(type(item) is dict and set(META) <= item.keys(), path)
        key = _name(item["name"], path)
        require(key not in seen, path + ".duplicate")
        seen.add(key)
        require(item["expect"] in EXPECT, path + ".expect")
        require(type(item["required"]) is bool, path + ".required")
        state = snapshot({k: v for k, v in item.items() if k not in META}, profile, valid)
        result.append({"name": item["name"], "role": item["role"], **state,
                       "expect": item["expect"], "required": item["required"]})
    return result


def evaluate(active, draft, scenarios, compatible=None):
    """Compare the published and the draft graph on every scenario.

    A failure is a required scenario whose outcome differs from the expectation; it
    blocks publication. Any other change of behaviour is a warning that needs a reason.
    """
    results, failures, warnings = [], [], []
    for item in scenarios:
        try:
            if compatible is not None:
                compatible(item)
        except ValueError:
            row, ok = {"status": "incompatible"}, False
        else:
            row = compare(active, draft, item["role"], {k: item[k] for k in STATE})
            ok = bool(row["after"]["path"]) == (item["expect"] == "success")
        results.append({"name": item["name"], "required": item["required"], "expect": item["expect"], "ok": ok, **row})
        if item["required"] and not ok:
            failures.append(item["name"])
        elif not ok or row["status"] not in ("same", "first", "blocked"):
            warnings.append(item["name"])
    return {"results": results, "failures": failures, "warnings": warnings}


def latest(tenant, code):
    """The current set of a profile. Before the first save the default set applies, unconfirmed."""
    from axon.models import Audit
    # Saves are serialized under the profile row lock, so the newest record is the current set.
    payload = (Audit.objects.filter(tenant=tenant, topic=TOPIC, payload__code=code)
               .order_by("-created_at").values_list("payload", flat=True).first())
    if payload is None:
        return {"version": 0, "scenarios": default_set(code), "confirmed": False}
    return {"version": payload["version"], "scenarios": payload["scenarios"], "confirmed": True}


def save(tenant, actor, code, data, valid):
    """Store a new version of the set. The caller holds an atomic transaction."""
    from architecture.profiles.validator import keys
    from axon.core.common import Conflict
    from axon.models import Audit, Profile
    keys(data, {"version", "scenarios"}, "body")
    obj = Profile.objects.select_for_update().get(tenant=tenant, code=code)
    current = latest(tenant, code)
    if type(data["version"]) is not int or data["version"] != current["version"]:
        raise Conflict("stale_scenarios")
    scenarios = check_set(data["scenarios"], obj.draft["profile"], valid)
    Audit.objects.create(tenant=tenant, actor=actor, topic=TOPIC,
                         payload={"code": code, "version": current["version"] + 1, "scenarios": scenarios})
    return latest(tenant, code)
