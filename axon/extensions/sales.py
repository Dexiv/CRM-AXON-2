"""Sales-specific templates, policy simulations, access checks and offer evidence.

No persistence or request handling. Callers supply the approved configuration,
current scope, validated facts and server time.
"""
import json
import re
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings


from architecture.memory import reducer
from architecture.profiles import validator
from .. import campaigns, supply
from ..core.common import Conflict, digest


def language(profile):
    from ..lab.vocabulary import language as vocabulary
    return vocabulary(profile)


def service_id(config: dict) -> str:
    return config["profile"]["adapter"]


def starter_guidance(name):
    # The template name comes from the closed registry. Freeze the editable
    # instructions in the draft rather than reading a file during conversation.
    root = Path(__file__).resolve().parents[1] / "examples"
    return json.loads((root / (name + ".assistant.json")).read_text("utf-8"))


def template(name, code):
    if name not in ("hotel", "sport"):
        raise ValueError("template")
    root = Path(__file__).resolve().parents[1]
    profile = validator.load_profile(root.parent / "architecture" / "profiles" / (name + ".json"))
    profile["id"] = code
    policy = None
    if name == "hotel":
        policy = json.loads((root / "campaigns" / "sample.json").read_text(encoding="utf-8"))
    return {"profile": profile, "policy": policy, "catalog": supply.fixtures(name)}


def valid(spec, value):
    return validator.valid_value(spec, value)


def validate(code, config):
    allowed = {"profile", "policy", "catalog"}
    validator.require(type(config) is dict, "config")
    validator.require(not {"phrases", "assistant"} <= config.keys(),
                      "Выберите только один режим — инструкции assistant или словарь phrases.")
    validator.keys(config, allowed | (config.keys() & {"phrases", "assistant", "pipeline"}), "config")
    p = config["profile"]
    validator.validate(p)
    validator.require(p["id"] == code, "id")
    if "pipeline" in config:
        from ..core.pipeline import validate as validate_pipeline
        validate_pipeline(p, config["pipeline"])
    if "assistant" in config:
        from ..core.instructions import validate as validate_instructions
        validate_instructions(p, config["assistant"])
    if "phrases" in config:
        from ..lab.phrases import validate as validate_phrases
        validate_phrases(p, config["phrases"], language(p))
    if service_id(config) == "exely":
        campaigns.validate(config["policy"])
        calendar=config.get("assistant",{}).get("calendar")
        if calendar:
            validator.require((calendar["start"],calendar["end"])==("check_in","check_out"),"calendar.order")
        labels=(calendar or {}).get("events",{})
        public={r["id"] for r in config["policy"]["campaigns"] if r["entitlement"] is None}
        validator.require(labels.keys()<=public,"calendar.campaign")
        grants = [r["entitlement"] for r in config["policy"]["campaigns"]
                  if r["entitlement"] is not None]
        validator.require(len(grants) == len(set(grants)), "duplicate_campaign_grant")
    else:
        validator.require(config["policy"] is None, "policy")
    supply.validate(p, config["policy"], config["catalog"])


def grant_scopes(active):
    """Per-property and per-rule evidence. Reusing a key cannot carry a guest to a new event."""
    policy = active.config["policy"] or {"campaigns": []}
    return {rule["entitlement"]: digest([str(active.profile_id), rule])
            for rule in policy["campaigns"] if rule["enabled"] and rule["entitlement"]}


def grant_record(chat, key, scope):
    record={"key":key,"scope":scope}
    # A returning sender shares a CRM card, not proof of entitlement.
    # Legacy unbound records remain valid only in isolated web chats.
    if chat is not None and getattr(chat,"channel_thread",None) is not None:
        record["conversation"]=str(chat.pk)
    return record


def confirmed(active, customer, chat=None):
    scopes = grant_scopes(active)
    return [key for key, scope in scopes.items()
            if grant_record(chat,key,scope) in customer.entitlements]


def request_receipt(profile,source):
    # Only after the request and its CRM receipt have been written. Payment and
    # fulfillment belong to a separate, verified business operation.
    prefix="Демо. " if source=="fixture" else ""
    if profile["adapter"]=="exely":
        return (prefix+"Спасибо! Передал заявку в отдел продаж на рассмотрение. Подтверждения бронирования пока нет. "
                "Менеджер свяжется с вами, чтобы согласовать детали и предоплату.")
    return (prefix+"Спасибо! Заявка передана на рассмотрение. Подтверждения записи пока нет. "
            "Менеджер свяжется с вами, чтобы уточнить детали.")


def unsupported_rooms(adapter, facts):
    return (settings.AXON_FIXTURES and adapter == "exely" and "rooms" in facts
            and not supply.supports_room_count(facts["rooms"]))


def options(config, facts, grants, today):
    """Local source only. A future HTTP adapter must run outside DB locks."""
    if not settings.AXON_FIXTURES:
        return {}, "source_unavailable"
    profile = config["profile"]
    if service_id(config) == "exely":
        days = (date.fromisoformat(facts["check_in"]) - date.fromisoformat(today)).days
        validator.require(0 <= days <= 365, "unsupported_dates")
    unavailable = set()
    rates = supply.lookup(profile, config["catalog"], facts, unavailable=unavailable)
    if service_id(config) == "exely":
        if unsupported_rooms("exely", facts):
            return {}, "unsupported_room_count"
        # Stock is meaningful only for an eligible rate matching this party and stay.
        decision = campaigns.decide(config["policy"], check_in=facts["check_in"],
                                    check_out=facts["check_out"], as_of=today,
                                    rate_ids=[*rates, *sorted(unavailable)], entitlements=frozenset(grants))
        rates = {k: rates[k] for k in decision.rates if k in rates}
        if not rates and decision.rates:
            return {}, "stay_unavailable"
        return rates, decision.reason
    return rates, "ok" if rates else "no_match"


def session_preview(config, facts, today):
    """Read-only comparison. Never infer a customer's choice from catalog order."""
    if (service_id(config) != "sport" or "session_id" in facts
            or not {"service", "kind", "participants"} <= facts.keys()):
        return []
    profile = config["profile"]
    if "search" not in validator.allowed(profile, "intake", facts):
        return []
    field = next(f for f in profile["fields"] if f["id"] == "session_id")
    sessions = sorted({row["session_id"] for row in config["catalog"].values()
                       if row["session_id"] and row["service"] == facts["service"]
                       and row["kind"] == facts["kind"] and validator.valid_value(field, row["session_id"])})
    result = []
    for session in sessions:
        query = dict(facts, session_id=session)
        quote_stage(profile, query)
        rates, reason = options(config, query, (), today)
        if reason == "source_unavailable":
            return []
        # A session with multiple prices needs an explicit tariff choice.
        if len(rates) != 1:
            continue
        key, = rates
        item = rates[key]
        calculation = basis(config, key, query)
        if Decimal(calculation["amount"]) * calculation["quantity"] != Decimal(item["total"]):
            raise ValueError("calculation_mismatch")
        result.append((session, key, item))
        if len(result) == 3:
            break
    return result


def missing(state):
    return tuple(dict.fromkeys(reducer.missing(state, "search") + reducer.missing(state)))


def collection_candidates(state, needs, steps, priority):
    """Narrow the next question only. The full missing list still gates pricing."""
    # A session cannot be validated before the service and kind are known,
    # even if a model or an ungrouped priority list asks for it first.
    if state.adapter == "sport" and not {"service", "kind"} <= state.fields.keys():
        needs = [key for key in needs if key != "session_id"]
    if not steps:
        return needs
    for key in priority:
        if key in needs:
            return [key]
    for step in steps:
        candidates = [key for key in needs if key in step["fields"]]
        if candidates:
            return candidates
    return needs


def looks_like_code(raw):
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,62}[0-9]", raw))


def known_code(config, key, raw, facts):
    return any(item.get(key) == raw and all(item.get(k) == facts.get(k) for k in ("kind", "service"))
               for item in config["catalog"].values())


def validated_patch(state, proposal, today):
    """Keep supported facts from a text turn and clear only unusable dependencies.

    Never fill in a guessed date, session or occupancy. Structured commands are
    validated separately and still reject the entire invalid request.
    """
    patch = dict(proposal)
    facts = {k: v.value for k, v in state.fields.items()} | patch
    if state.adapter == "sport":
        slot = patch.get("session_id")
        if slot is not None:
            if facts.get("kind") != "class" or not facts.get("service"):
                patch["session_id"] = None
                if facts.get("kind") == "membership":
                    # An explicit slot contradicts a membership. Require a new choice.
                    patch["kind"] = None
                return patch, "Уточните услугу и вид записи для указанного занятия."
            if not validator.valid_value(state.specs["session_id"], slot):
                patch["session_id"] = None
                return patch, "Не удалось проверить код занятия."
        return patch, None

    if state.adapter != "exely":
        return patch, None
    hints = []
    ages = patch.get("children_ages")
    if ages is not None and not validator.valid_value(state.specs["children_ages"], ages):
        patch["children_ages"] = None
        hints.append("Укажите возраст каждого ребёнка через запятую или напишите «нет».")

    # Distinguish an impossible arrival from an inconsistent pair. A valid
    # arrival survives a bad departure, so a guest can correct just one field.
    arrival = date.fromisoformat(facts["check_in"]) if facts.get("check_in") else None
    departure = date.fromisoformat(facts["check_out"]) if facts.get("check_out") else None
    if arrival and not 0 <= (arrival - today).days <= 365:
        patch["check_in"] = None
        arrival = None
        hints.append("Можно проверить заезд с сегодняшнего дня на 365 дней вперёд.")
    if departure and ((arrival and not 1 <= (departure - arrival).days <= 100)
                      or (not arrival and not 1 <= (departure - today).days <= 465)):
        patch["check_out"] = None
        hints.append("Выезд должен быть позже заезда. Можно проверить до 100 ночей.")
    return patch, " ".join(hints) or None


def quote_stage(profile, facts):
    stage = "intake"
    search_allowed = False
    edges = {(t["from"], t["event"]): t["to"] for t in profile["transitions"]}
    while True:
        permitted = validator.allowed(profile, stage, facts)
        search_allowed |= "search" in permitted
        if (stage, "details_complete") not in edges:
            break
        stage = edges[stage, "details_complete"]
    validator.require(search_allowed and "quote" in permitted, "quote_denied")
    return edges[stage, "offer_verified"]


def simulation_day(data, today):
    requested = data.pop("as_of", today)
    validator.require(isinstance(requested, str) and date.fromisoformat(requested).isoformat() == requested
                      and requested >= today, "as_of")
    return requested


def preview(obj, data, today):
    today = simulation_day(data, today)
    validator.keys(data, ("action", "steps", "grants"), "preview")
    steps, grants = data["steps"], data["grants"]
    validator.require(type(steps) is list and 1 <= len(steps) <= 20 and type(grants) is list
                      and all(isinstance(k, str) for k in grants), "steps")
    p = obj.draft["profile"]
    scope = reducer.Scope(str(obj.tenant_id), "preview", "preview", p["id"], 1)
    state = reducer.start(scope, p)
    results = []
    for i, patch in enumerate(steps, 1):
        state = reducer.apply(state, reducer.Event(scope, str(i), i, "fields", patch))
        needs = missing(state)
        if needs:
            results.append({"missing": needs})
        else:
            facts = {k: v.value for k, v in state.fields.items()}
            quote_stage(p, facts)
            rates, reason = options(obj.draft, facts, grants, today)
            results.append({"rates": rates, "reason": reason})
    return {"simulation": True, "steps": results, "revision": obj.draft_revision, "as_of": today}


def propose(obj, data, today):
    """A non-writing interface for a future setup assistant. No price or grant edits."""
    today = simulation_day(data, today)
    validator.keys(data, ("action", "revision", "rule"), "proposal")
    if type(data["revision"]) is not int or data["revision"] != obj.draft_revision:
        raise Conflict("stale_draft")
    rule = data["rule"]
    candidate = deepcopy(obj.draft)
    policy = candidate["policy"]
    validator.require(policy is not None and type(rule) is dict, "hotel_rule")
    # Validate the structure before using any ID, date or length supplied by the caller.
    campaigns.validate({"version": 1, "regular_rates": [], "campaigns": [rule]})
    old = next((r for r in policy["campaigns"] if r["id"] == rule["id"]), None)
    warnings = []
    if old:
        validator.require(set(rule["rates"]) == set(old["rates"]), "rate_change")
        if old != rule and (old["entitlement"] or rule["entitlement"]):
            warnings.append("eligibility_changed")
        if old["mode"] == "exclusive" and (not rule["enabled"] or rule["mode"] != "exclusive"
                                            or old["from"] < rule["from"] or old["until"] > rule["until"]):
            warnings.append("regular_sales_may_reopen")
        policy["campaigns"].remove(old)
    else:
        validator.require(set(rule["rates"]) <= set(policy["regular_rates"]), "unknown_rate")
        policy["regular_rates"] = [k for k in policy["regular_rates"] if k not in rule["rates"]]
        warnings.append("rates_removed_from_regular")
    policy["campaigns"].append(rule)
    validate(obj.code, candidate)
    if not policy["regular_rates"]:
        warnings.append("no_regular_rates")

    # Simulate authorization only. These identifiers are deliberately independent of stock.
    day = timedelta(days=1)
    periods = set()
    grants = {None}
    for entry in (old, rule):
        if not entry:
            continue
        grants.add(entry["entitlement"])
        start = date.fromisoformat(entry["from"])
        end = date.fromisoformat(entry["until"])
        periods.update([(start - day, start), (start - day, start + day),
                        (start, end), (start, start + day), (end, end + day)])
        if entry["from"] < today < entry["until"]:
            periods.add((date.fromisoformat(today), date.fromisoformat(today) + day))
        for n in entry.get("nights", ()):
            periods.add((start, start + n * day))
    matrix = []
    for begin, end in sorted(periods):
        if begin.isoformat() < today:
            continue
        for grant in sorted(grants, key=lambda x: x or ""):
            row = {"check_in": begin.isoformat(), "check_out": end.isoformat(), "grant": grant}
            for key, config in (("before", obj.draft), ("after", candidate)):
                result = campaigns.decide(
                    config["policy"], check_in=row["check_in"], check_out=row["check_out"],
                    as_of=today, rate_ids=sorted(config["catalog"]),
                    entitlements=frozenset([grant]) if grant else frozenset())
                row[key] = {"rates": result.rates, "reason": result.reason}
            matrix.append(row)
    return {"simulation": True, "scope": "policy_only", "as_of": today,
            "revision": obj.draft_revision, "policy": policy, "warnings": warnings, "checks": matrix}


def basis(config, rate, facts):
    """Store a reconstruction of the fixture calculation, excluding private fields."""
    row = config["catalog"][rate]
    if service_id(config) == "sport":
        return {"unit": "participant", "quantity": facts["participants"], "amount": row["unit"],
                "service": row["service"], "kind": row["kind"], "session": row["session_id"]}
    nights = (date.fromisoformat(facts["check_out"]) - date.fromisoformat(facts["check_in"])).days
    stay = {k: facts[k] for k in ("check_in", "check_out", "rooms", "adults", "children_ages")}
    if "guest_count" in facts:
        stay["guest_count"] = facts["guest_count"]
    stay.update(category=row["category"], nights=nights)
    if "packages" in row:
        return dict(stay, unit="package", quantity=1, amount=row["packages"][str(nights)])
    return dict(stay, unit="night", quantity=nights, amount=row["nightly"])
