"""Publishing checks for business-authored, non-executable assistant guidance.

The screening below catches common accidental disclosures. It is not a
guarantee of anonymization and does not confer any authority on the prompt.
"""
from datetime import date
import json
import re
from unicodedata import normalize

from architecture.profiles.validator import ID, LABEL, distinct, keys, require, string


_PROTECTED = frozenset("""
    price total amount currency cost rate discount stock availability inventory payment
    status stage mode operation action offer receipt confirmed consent confirmation accept
    approved approval permissions permission privileges role actor owner admin entitlement
    entitlements grants grant verified tenant token contact password secret custom private
    credentials authorization pin otp email phone telephone mobile passport address recipient
    whatsapp telegram instagram api key auth login assistant instructions prompt guidance
    system tools tool workflow submit submitted staff employee organization
    цена стоимость сумма скидка статус наличие согласие подтверждение права роль доступ полномочия
    оплата итого валюта почта логин ключ
""".split())
_RESTRICTED_LABEL = re.compile(
    r"\b(?:телефон|контакт|адрес|почт|парол|паспорт|секрет|согласие|подтвержд|"
    r"скидк|тариф|стоимост|полномочи|платеж|платёж|токен|реквизит)\w*\b|"
    r"\b(?:e[- ]mail|номер карты|api[-_ ]?key|access[-_ ]?token|webhook)\b", re.I)
_SENSITIVE = re.compile(
    r"@|://|\b(?:www\.|t\.me/|wa\.me/|mailto:|tel:)|\b[a-z0-9-]+\.[a-z]{2,}\b|"
    r"\b(?:password|passphrase|passwd|bearer|authorization|credentials?|token|secret|"
    r"(?:api|private|secret)[ _-]?key|(?:access|refresh)[ _-]?token|client[ _-]?secret|"
    r"phone|e[- ]?mail|address|passport|телефон\w*|почт\w*|адрес\w*|паспорт\w*|"
    r"парол\w*|секрет\w*|токен\w*|ключ\s+(?:доступа|api))\b|"
    r"(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|akia|aiza)[a-z0-9_-]{6,}|"
    r"(?<![a-z0-9_+/=-])(?=[a-z0-9_+/=-]*[0-9])[a-z0-9_+/=-]{32,}|"
    r"(?:\d[\s().+/_–—-]*){6}\d", re.I)
_ISO = re.compile(r"(?<![\d+])[0-9]{4}-[0-9]{2}-[0-9]{2}(?!\d)")


def public_field(spec, private):
    """Expose only declared, public customer inputs. No interpreter dependency."""
    if not isinstance(spec, dict) or spec.get("private") or spec.get("custom"):
        return False
    name = spec.get("id")
    if not isinstance(name, str) or not name or name in private or not isinstance(spec.get("title", ""), str):
        return False
    label = normalize("NFKC", name + " " + spec.get("title", ""))
    label = re.sub(r"([a-z])([A-Z])", r"\1 \2", label).casefold().replace("_", " ")
    return (_PROTECTED.isdisjoint(re.findall(r"[^\W\d_]+", label))
            and not _RESTRICTED_LABEL.search(label) and not _SENSITIVE.search(label))


def _screen(value, limit, path):
    require(type(value) is str and 1 <= len(value) <= limit and value.strip() == value
            and all(ch.isprintable() or ch == "\n" for ch in value), path)

    def calendar(match):
        try:
            date.fromisoformat(match[0])
        except ValueError:
            return match[0]
        return "DATE"

    normalized = normalize("NFKC", value)
    require(not _SENSITIVE.search(_ISO.sub(calendar, normalized)), path + ".sensitive")


def validate_integer_lists(lists, text_fields, codes):
    path = "assistant.integer_lists"
    require(type(lists) is dict and lists.keys() <= text_fields.keys(), path)
    for name, limits in lists.items():
        keys(limits, {"min", "max", "max_items"}, path)
        low, high, count = limits["min"], limits["max"], limits["max_items"]
        require(type(low) is type(high) is type(count) is int
                and 0 <= low <= high <= 10**9 and 1 <= count <= 32, path)
        capacity = text_fields[name].get("max_length")
        csv_length = count * len(str(high)) + count - 1
        require(type(capacity) is int and csv_length <= capacity
                and all(len(code) <= capacity for code in codes.get(name, ())), path)


def validate_collection_steps(steps, allowed):
    """Groups only rank public questions. They cannot declare rules or operations."""
    path = "assistant.collection_steps"
    require(type(steps) is list and len(steps) <= 32, path)
    ids, titles, remaining = set(), set(), set(allowed)
    for i, step in enumerate(steps):
        where = f"{path}[{i}]"
        keys(step, {"id", "title", "fields"}, where)
        name, title, fields = step["id"], step["title"], step["fields"]
        string(name, ID, where + ".id")
        string(title, LABEL, where + ".title")
        _screen(name, 48, where + ".id")
        _screen(title, 80, where + ".title")
        label = normalize("NFKC", title).casefold()
        require(name not in ids, where + ".id")
        require(label not in titles, where + ".title")
        distinct(fields, remaining, where + ".fields")
        require(fields, where + ".fields")
        ids.add(name)
        titles.add(label)
        remaining.difference_update(fields)


def continuity(profile, settings):
    """Optional policy. No identity fields, historical text or executable rules."""
    path = "assistant.continuity"
    keys(settings, {"preferences", "days", "states"}, path)
    choices, states = settings["preferences"], settings["states"]
    require(type(settings["days"]) is int and 1 <= settings["days"] <= 90, path)
    allowed = {f["id"] for f in profile["fields"] if f["type"] == "choice"
               and public_field(f, profile.get("private", ())) and not f["id"].startswith("custom_")}
    require(type(choices) is list and len(choices) <= 5
            and all(type(k) is str and k in allowed for k in choices)
            and len(set(choices)) == len(choices), path+".preferences")
    require(type(states) is dict and len(states) <= 16 and (choices or states), path+".states")
    reachable = {"start"}
    for code, rule in states.items():
        require(type(code) is str and re.fullmatch("[a-z][a-z_]{0,31}", code) and code!="start", path)
        keys(rule, {"from","minutes","labels"}, path)
        parents = rule["from"]
        require(type(parents) is list and 1 <= len(parents) <= 17
                and all(type(k) is str and (k in states or k=="start") for k in parents)
                and len(set(parents)) == len(parents), path+".from")
        require(type(rule["minutes"]) is int and 1 <= rule["minutes"] <= 1440, path+".minutes")
        keys(rule["labels"], {"ru","ky","en"}, path+".labels")
        for label in rule["labels"].values():
            _screen(label, 64, path+".label")
            require(re.fullmatch(r"[^\W\d_]+(?:[ -][^\W\d_]+)*",label),path+".label")
    for _ in states:
        reachable.update(k for k,v in states.items() if reachable.intersection(v["from"]))
    require(states.keys() <= reachable, path+".unreachable")


def calendar_policy(profile, cfg):
    keys(cfg, {"start","end","weekend","events"}, "assistant.calendar")
    allowed={f["id"] for f in profile["fields"] if f["type"]=="date"
             and public_field(f,profile.get("private",()))}
    require(all(type(cfg[k]) is str and cfg[k] in allowed for k in ("start","end"))
            and cfg["start"]!=cfg["end"],"calendar.fields")
    days=cfg["weekend"]
    require(type(days) is list and len(days)==2 and all(type(d) is int for d in days)
            and 1<=days[0]<=days[1]<=7,"calendar.weekend")
    events=cfg["events"]
    require(type(events) is dict and len(events)<=12,"calendar.events")
    for key,label in events.items():
        require(type(key) is str and ID.fullmatch(key),"calendar.key")
        _screen(label,64,"calendar.title")
        require(re.fullmatch(r"[^\W\d_]+(?:[ -][^\W\d_]+)*",label),"calendar.title")
    require(len({label.casefold() for label in events.values()})==len(events),"calendar.duplicate")


def validate(profile, settings):
    """Validate the entire optional block. Never include a submitted value in errors."""
    require(type(settings) is dict, "assistant")
    optional = {"guides", "codes", "questions", "followup_questions", "question_order", "integer_lists",
                "review_changes", "continuity", "question_translations"}
    if "calendar" in settings:
        optional.add("calendar")
        calendar_policy(profile,settings["calendar"])
    if "continuity" in settings:
        continuity(profile,settings["continuity"])
    if profile.get("schema_version") == 1:
        optional.add("collection_steps")
    keys(settings, {"instructions", "field_guidance"} | (settings.keys() & optional), "assistant")
    instructions, guidance = settings["instructions"], settings["field_guidance"]
    _screen(instructions, 2000, "assistant.instructions")
    private = set(profile.get("private", ()))
    allowed = {spec["id"] for spec in profile["fields"] if public_field(spec, private)}
    if "collection_steps" in settings:
        validate_collection_steps(settings["collection_steps"], allowed)
    order = settings.get("question_order", [])
    require(type(order) is list and len(order) <= len(allowed)
            and all(type(key) is str and key in allowed for key in order)
            and len(set(order)) == len(order), "assistant.question_order")
    require(type(guidance) is dict and guidance.keys() <= allowed, "assistant.field_guidance")
    for text in guidance.values():
        _screen(text, 320, "assistant.field_guidance")
    guides = settings.get("guides", {})
    require(type(guides) is dict and len(guides) <= 12 and guides.keys() <= allowed, "assistant.guides")
    for guide in guides.values():
        keys(guide, {"scope","answers"}, "assistant.guides")
        _screen(guide["scope"], 200, "assistant.guides.scope")
        answers = guide["answers"]
        require(type(answers) is dict and 1 <= len(answers) <= 6, "assistant.guides.answers")
        for language, text in answers.items():
            require(type(language) is str and re.fullmatch("[a-z]{2,3}",language), "assistant.guides.language")
            _screen(text, 450, "assistant.guides.answer")
            require(not any(c in text for c in "\n?？؟") and public_field({"id":"faq","title":text}, ()),
                    "assistant.guides.answer")
    questions = settings.get("questions", {})
    require(type(questions) is dict and questions.keys() <= allowed, "assistant.questions")
    followups = settings.get("followup_questions", {})
    require(type(followups) is dict and followups.keys() <= questions.keys()
            and all(value != questions[key] for key,value in followups.items()), "assistant.followup_questions")
    translations = settings.get("question_translations", {})
    require(type(translations) is dict and translations.keys() <= questions.keys(),
            "assistant.question_translations")
    localized = []
    for row in translations.values():
        require(type(row) is dict and row and row.keys() <= {"ru", "en", "ky"},
                "assistant.question_translations")
        localized.extend(row.values())
    for question in (*questions.values(), *followups.values(), *localized):
        _screen(question, 180, "assistant.questions")
        require(question.endswith("?") and question.count("?") == 1 and "\n" not in question,
                "assistant.questions")
    codes = settings.get("codes", {})
    text_fields = {f["id"]: f for f in profile["fields"] if f["type"] == "text" and f["id"] in allowed}
    require(type(codes) is dict and codes.keys() <= text_fields.keys(), "assistant.codes")
    for values in codes.values():
        require(type(values) is list and 1 <= len(values) <= 16, "assistant.codes")
        for value in values:
            _screen(value, 30, "assistant.codes")
            require(re.fullmatch("[a-z][a-z0-9_]*", value), "assistant.codes")
    validate_integer_lists(settings.get("integer_lists", {}), text_fields, codes)
    reviews = settings.get("review_changes", {})
    require(type(reviews) is dict and reviews.keys() <= allowed
            and all(rule == "changed" or (rule == "shorter_list" and key in settings.get("integer_lists", {}))
                    for key, rule in reviews.items()), "assistant.review_changes")
    require(len(instructions) + sum(map(len, guidance.values())) <= 6000 and
            len(json.dumps(settings, ensure_ascii=False).encode("utf-8")) <= 12 * 1024,
            "assistant.size")
