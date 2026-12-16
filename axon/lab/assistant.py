"""Interpret one user turn. The provider proposes facts and cannot execute operations.

Only a server-approved schema and current facts belong here. Private fields are
excluded from structured context. The new text itself is sent verbatim and can
contain personal data. Keep this local until input redaction and external data
handling have been implemented. A remote adapter must enforce its own deadline.

Provider output is exactly {"turn_id": "...", "intent": "update", "changes":
[{"field": "quantity", "value": 2, "span": [8, 9]}]}. Offsets are Python Unicode
code points in the original text, end exclusive. Other intents have no changes.
Literal evidence establishes the value's origin, not the speaker's entire intent.
"""
from copy import deepcopy
import re
import unicodedata
from typing import Callable

from .language import per_unit
from ..core.process import valid as valid_value


from ..core.proposal import Proposal


# Defense in depth. The publishing service must own the set of editable fields.
_PROTECTED = {
    "price", "total", "amount", "currency", "cost", "rate", "discount", "stock", "availability",
    "status", "stage", "mode", "operation", "action", "offer", "receipt", "confirmed", "consent",
    "confirmation", "accept", "approved", "approval", "permissions", "permission", "privileges",
    "role", "actor", "owner", "admin", "entitlement", "entitlements", "grants", "grant", "verified",
    "tenant", "token", "contact", "password", "secret",
    "цена", "стоимость", "сумма", "скидка", "статус", "наличие", "согласие", "подтверждение",
    "права", "роль", "доступ", "полномочия",
}
_AMBIGUOUS = re.compile(r"\?|\b(?:если|или|либо|возможно|может|не|неточно|вместо|if|or|not)\b", re.I)
_THANKS = re.compile(
    r"(?:(?:ясно|понятно|хорошо|ок|окей|понял[аи]?|отлично)[,\s!]+)?"
    r"(?:(?:большое|огромное)\s+спасибо|спасибо(?:\s+(?:большое|огромное|вам))?|"
    r"благодарю(?:\s+вас)?|рахмат|thanks|thank you)[.! 🙏😊👍]*", re.I)
_PAUSE = re.compile(
    r"(?:(?:я|мы)\s+)?(?:ещ[её]\s+)?(?:думаю|думаем|подумаю|подумаем|уточню|уточним|"
    r"секунду|минутку|одну минуту|подождите(?:,?\s+пожалуйста)?)[.! ]*", re.I)
_UNSUPPORTED_ACTION = re.compile(
    r"\b(?:спиши(?:те)?|списать|сним(?:и|ите)|снять|переведи(?:те)?|верн(?:и|ите)|возвратите)\s+"
    r"(?:(?:мне|сейчас|сразу|нам|пожалуйста)\s+){0,2}(?:деньги|оплату|средства|сумму|с\s+карт\w*|\d+)\b|"
    r"\b(?:подтверди(?:те)?|подтвердить)\s+(?:сразу\s+)?(?:бронь|бронирование|оплату|запись)\b|"
    r"\b(?:charge\s+(?:my|the)\s+card|refund\s+(?:me|my\s+payment)|confirm\s+(?:the|my)\s+booking)\b",
    re.I)
_HUMAN = re.compile(
    r"\b(?:менеджер[а-я]*|оператор[а-я]*|сотрудник[а-я]*|человек[а-я]*|специалист[а-я]*)\b", re.I)
_CORRECT = re.compile(r"(?:исправ(?:ь|ьте|ить)|измен(?:и|ите|ить)|поменя(?:й|йте|ть))\s+", re.I)
_WORDS = {"один": 1, "одна": 1, "два": 2, "две": 2, "двое": 2, "три": 3,
          "трое": 3, "четыре": 4, "четверо": 4, "пять": 5}


def _public(spec, private):
    words = re.findall(r"[^\W_]+", (spec["id"] + " " + spec["title"]).casefold())
    return spec["id"] not in private and _PROTECTED.isdisjoint(words)


def _literal(spec, raw):
    """Only deterministic normalizations. Dates and text must be literal."""
    value = raw
    if spec["type"] == "number":
        value = int(raw) if re.fullmatch(r"-?[0-9]{1,10}", raw) else _WORDS.get(raw.casefold())
    elif spec["type"] == "choice":
        value = next((v for v in spec["values"] if v.casefold() == raw.casefold()), None)
    elif spec["type"] == "boolean":
        value = {"да": True, "нет": False, "true": True, "false": False}.get(raw.casefold())
    if not valid_value(spec, value):
        raise ValueError("invalid_value")
    return value


def _aliases(fields):
    aliases = {}
    for spec in fields:
        for name in (spec["id"], spec["title"]):
            key = name.strip().casefold()
            if key in aliases and aliases[key] != spec:
                aliases[key] = None  # ambiguous title
            else:
                aliases[key] = spec
    return aliases


def _explicit(text, fields):
    """Parse all named assignments atomically. None means ordinary prose."""
    aliases = _aliases(fields)
    changes = []
    # Preserve commas inside a value, e.g. a list of numbers.
    parts = list(re.finditer(r"[;\n]|,(?=\s*[\w .-]{1,80}\s*[:=])", text))
    start = 0
    for end in [m.start() for m in parts] + [len(text)]:
        part = text[start:end].strip()
        command = _CORRECT.match(part)
        clean = part[command.end():] if command else part
        split = re.split(r"\s+на\s+|[:=]" if command else r"[:=]", clean, maxsplit=1, flags=re.I)
        if len(split) == 1:
            if not parts and not command:
                return None
            raise ValueError("incomplete")
        name, raw = (x.strip() for x in split)
        spec = aliases.get(name.casefold())
        if (not spec or not raw or any(c["field"] == spec["id"] for c in changes)
                or re.search(r"(?:,|\bи)\s*" + _CORRECT.pattern, raw, re.I)
                or re.search(r"\bи\s+[\w .-]{1,80}\s*(?:[:=]|\sна\s)", raw, re.I)):
            raise ValueError("ambiguous")
        stop = start + len(text[start:end].rstrip())
        changes.append({"field": spec["id"], "value": _literal(spec, raw),
                        "span": [stop - len(raw), stop]})
        start = end + 1
    return changes


def declines_human(text):
    role = r"(?:оператор|менеджер|сотрудник|специалист|человек)\w*"
    return bool(re.search(
        rf"\b(?:не\s+(?:нуж\w+|надо|хочу|позови\w*|зов\w*|приглаша\w*|подключ\w*|перевод\w*|соедин\w*|давай\w*)"
        rf"(?:\s+\w+){{0,4}}\s+|без\s+){role}\b|\b{role}\s*,?\s+не\s+(?:нуж\w*|надо|хочу)\b|"
        r"\b(?:don't|do not|no|not)\b[^,.;!?]{0,40}\b(?:agent|manager|operator|human|real person)\b|"
        r"\b(?:оператор|менеджер)\w*\s+керек\s+эмес\b", text, re.I))


def only_refusal(text):
    # A mixed correction ("не надо оператора, даты другие") must still
    # suspend any outstanding offer instead of silently keeping it valid.
    words = re.findall(r"\w+", text.casefold())
    return bool(words) and all(re.fullmatch(
        r"оператор\w*|менеджер\w*|сотрудник\w*|специалист\w*|человек\w*|"
        r"не|надо|нужен|нужна|нужно|хочу|зовите|подключайте|без|спасибо|пожалуйста|"
        r"керек|эмес|i|don|t|do|no|not|want|need|a|an|human|agent|operator|manager", w) for w in words)


def human_request(text):
    # Negation is clause-local. "Позовите менеджера, не могу оплатить"
    # and "Не зовите менеджера" have opposite meanings.
    normalized = re.sub(r",\s*не\s+(?=нуж|надо|хочу)", " не ", text.casefold())
    for part in re.split(r"[,;.!?\n]|\b(?:но|однако|but)\b", normalized):
        part = part.strip()
        if declines_human(part) or re.search(r"\b(?:если|if)\b", part):
            continue
        if re.fullmatch(r"(?:human|operator|agent|manager|операторго|менеджерге)", part):
            return True
        if re.search(r"\b(?:talk|speak|connect|transfer|need|want)\b.{0,55}\b(?:human|agent|operator|manager|real person)\b", part):
            return True
        if re.search(r"\b(?:операторго|менеджерге)\s+(?:кош|туташтыр|байланыштыр)\w*", part):
            return True
        # Only explicit requests to speak or transfer when the noun may denote a headcount.
        if _HUMAN.fullmatch(part):
            return True
        if re.fullmatch(r"(?:оператор|менеджер) керек", part):
            return True
        if not _HUMAN.search(part):
            continue
        if re.search(r"\b(?:дайте|дай|позови|пригласи|соедини|свяжи|переведи|передай|подключи|"
                     r"поговори|связаться|пообщаться|переключи)\w*\b", part):
            return True
        if (re.search(r"\b(?:хочу|нужен|нужна|можно|пожалуйста|живой)\b", part)
                and (re.search(r"\b(?:менеджер|оператор|сотрудник|специалист)\w*\b", part)
                     or re.search(r"(?:нужен|можно|хочу)\s+(?:(?:жив|настоящ)\w+\s+)?человек\w*\b", part))):
            return True
    return False


def _structured(context):
    """All changes must be reproducible from one coherent reading of this message."""
    text = context["text"]
    try:
        explicit = _explicit(text, context["fields"])
    except ValueError:
        if not context.get("lexicon"):
            raise
        explicit = None
    if explicit is not None:
        return explicit
    if context.get("lexicon"):
        from .language import extract
        vocabulary = dict(context["lexicon"])
        if context["facts"]:
            vocabulary["partial_dates"] = False
        changes = extract(text, context["fields"], vocabulary, context.get("today"))
        if changes:
            return changes
        if re.search(r"[:=;\n]", text):
            raise ValueError("incomplete")
    return None


def _unlabelled(spec, context, start, end):
    # In the absence of a binding from the profile, allow only a direct answer
    # to a single question. Extra prose can change a number's meaning.
    if context["missing"] != [spec["id"]]:
        return False
    before, after = context["text"][:start], context["text"][end:]
    if spec["type"] == "number":
        prefix = before.strip()
        if prefix and unicodedata.category(prefix[0]) == "So" and len(prefix) > 1:
            prefix = prefix[1:].lstrip()
        if prefix and prefix.casefold() not in {"нужно", "надо", "хочу"}:
            return False
        if spec["title"].casefold() in {"штук", "штуки", "шт"}:
            after = re.sub(r"^\s*(?:штук[аи]?|шт)\b", "", after, flags=re.I)
    return not after.strip(" .!") and (spec["type"] == "number" or not before.strip())


def local_provider(context: dict) -> dict:
    """Offline rules for named fields, corrections and a single unambiguous answer."""
    text = context["text"]
    result = {"turn_id": context["turn_id"], "intent": "clarify", "changes": []}
    if human_request(text):
        return {**result, "intent": "handoff"}
    if _AMBIGUOUS.search(text):
        return result
    try:
        changes = _structured(context)
        if changes is None and len(context["missing"]) == 1:
            key = context["missing"][0]
            spec = next(f for f in context["fields"] if f["id"] == key)
            # The live workflow binds numeric replies through followup.parse,
            # which checks the actual prompt and the grammatical role.
            if "asked" in context and spec["type"] == "number":
                return result
            if "asked" in context and context["asked"] != [key]:
                return result
            if spec["type"] in ("choice", "number", "boolean"):
                raw = text.strip()
                start = text.index(raw)
                changes = [{"field": key, "value": _literal(spec, raw),
                            "span": [start, start + len(raw)]}]
    except ValueError:
        return result
    return {**result, "intent": "update", "changes": changes} if changes else result


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _complete_number(text, start, end):
    """Do not extract '2' out of '-2', '12', '2.5', or '20%'."""
    prefix = text[:start]
    suffix = text[end:]
    return not (re.search(r"(?:[\w+-]|\d[.,])$", prefix)
                or re.match(r"(?:[\w%]|[.,]\d)", suffix))


def _validate(answer, context, specs, attempt):
    _check(type(answer) is dict and answer.keys() == {"turn_id", "intent", "changes"}
           and answer["turn_id"] == context["turn_id"], "envelope")
    intent, changes = answer["intent"], answer["changes"]
    _check(intent in ("update", "handoff", "clarify") and type(changes) is list
           and len(changes) <= len(specs) and bool(changes) == (intent == "update"), "intent")
    if intent != "update":
        reason = "provider_escalation" if intent == "handoff" else "ambiguous"
        return Proposal(intent, {}, reason, attempt)
    text = context["text"]
    _check(not _AMBIGUOUS.search(text), "ambiguous")
    expected = _structured(context)
    patch, spans = {}, {}
    for change in changes:
        _check(type(change) is dict and change.keys() == {"field", "value", "span"}, "change")
        key, value, span = change["field"], change["value"], change["span"]
        _check(type(key) is str and key in specs and key not in patch, "field")
        _check(type(span) is list and len(span) == 2 and all(type(n) is int for n in span)
               and 0 <= span[0] < span[1] <= len(text), "span")
        start, end = span
        _check(all(end <= left or right <= start for left, right in spans.values()), "overlap")
        _check(valid_value(specs[key], value), "value")
        if expected is None:
            if "asked" in context:
                if context.get("lexicon") or specs[key]["type"] != "text":
                    _check(context["asked"] == [key] and specs[key]["type"] != "number", "binding")
                else:
                    _check(context["missing"] == [key] and key not in context["facts"]
                           and (context["asked"] == [key] or not context["facts"]), "binding")
            if specs[key]["type"] == "number":
                _check(_complete_number(text, start, end), "partial_number")
            _check(_literal(specs[key], text[start:end]) == value, "value")
            if context.get("lexicon") or specs[key]["type"] != "text":
                _check(_unlabelled(specs[key], context, start, end), "binding")
        patch[key], spans[key] = value, (start, end)
    if expected is not None:
        _check({c["field"]: c for c in expected} == {c["field"]: c for c in changes}, "binding")
    elif text.strip().casefold() in {"да", "нет", "true", "false"}:
        _check(list(patch) == context["missing"] and len(patch) == 1
               and specs[next(iter(patch))]["type"] in ("choice", "boolean"), "ambiguous")
    return Proposal("update", patch, "validated", attempt, spans)


def staff_reason(text):
    """Apply before profile aliases, FAQ, date completion or external inference."""
    if human_request(text):
        return "human_requested"
    if _UNSUPPORTED_ACTION.search(text):
        return "operation_needs_staff"
    return None


def is_thanks(text):
    return len(text) <= 96 and bool(_THANKS.fullmatch(text.strip()))


def pause(text):
    return len(text) <= 96 and bool(_PAUSE.fullmatch(text.strip()))


def interpret(provider: Callable[[dict], dict], *, turn_id: str, text: str, fields: list[dict],
              facts: dict, missing: list[str], private: set[str], origin: dict | None = None,
              lexicon=None, today=None, asked=None, correctable=None) -> Proposal:
    """Return a proposal only. The caller owns permissions, state revision and writes."""
    _check(type(turn_id) is str and turn_id.strip() and type(text) is str and text.strip()
           and len(text) <= 8000, "invalid_turn")
    if reason := staff_reason(text):
        return Proposal("handoff", {}, reason, 0)
    if is_thanks(text):
        return Proposal("clarify", {}, "thanks", 0)
    if pause(text):
        return Proposal("clarify", {}, "pause", 0)
    if per_unit(text, lexicon):
        return Proposal("clarify", {}, "relative_quantity", 0)
    if declines_human(text):
        return Proposal("clarify", {}, "declined_handoff", 1)
    # Explicit private assignments should use the form. This catches named input,
    # not personal data in arbitrary prose, which still needs external redaction.
    private_names = {name.strip().casefold() for f in fields if f["id"] in private
                     for name in (f["id"], f["title"])}
    for part in re.split(r"[;,\n]", text):
        candidate = _CORRECT.sub("", part.strip(), count=1)
        pair = re.split(r"\s+на\s+|[:=]", candidate, maxsplit=1, flags=re.I)
        if len(pair) == 2 and pair[0].strip().casefold() in private_names:
            return Proposal("clarify", {}, "private_field", 0)
    keys = {"id", "title", "type", "min", "max", "max_length", "values"}
    specs = {f["id"]: {k: v for k, v in f.items() if k in keys}
             for f in fields if _public(f, private)}
    context = {"turn_id": turn_id, "text": text, "fields": list(specs.values()),
               "facts": {k: v for k, v in facts.items() if k in specs and valid_value(specs[k], v)},
               "missing": [k for k in missing if k in specs], "error": None}
    if lexicon:
        context.update(lexicon=lexicon, today=today)
    if asked is not None:
        context["asked"] = asked if len(asked) == 1 and asked[0] in specs else []
    if provider is local_provider and correctable in context["facts"]:
        context["correctable"] = correctable
    if origin and origin.get("status") == "approved":
        context["origin"] = {"kind": origin["kind"], "summary": origin["summary"][:1000]}
    for attempt in range(1, 4):
        try:
            answer = provider(deepcopy({**context, "attempt": attempt}))
        except Exception:
            return Proposal("handoff", {}, "provider_error", attempt)
        try:
            result = _validate(answer, context, specs, attempt)
            if provider is local_provider and result.intent == "clarify" and (lexicon or asked is not None):
                return _additional_evidence(context, result)
            return result
        except ValueError as error:
            context["error"] = str(error)
    return Proposal("handoff", {}, "invalid_response", attempt)


def _additional_evidence(context, fallback):
    # Only the local parser can produce normalization spanning multiple
    # fragments. A provider can never inject provisional memory into a proposal.
    from .revisions import correction
    from . import followup, fragments, speech

    text, fields = context["text"], context["fields"]
    vocab = dict(context.get("lexicon") or {})
    if context["facts"]:
        vocab["partial_dates"] = False
    fixed = correction(text, fields, vocab, context["facts"])
    if fixed:
        key, value, span = fixed
        return Proposal("update", {key: value}, "correction", 1, {key: span})
    previous = context.get("correctable")
    if previous and re.fullmatch(r"\s*не\s+[^,;!?]{1,40}?,?\s+а\s+[^,;!?]{1,40}[.!]?\s*", text, re.I):
        change = followup.parse(text, fields, vocab, context["facts"], [previous])
        if change and list(change["patch"]) == [previous]:
            return Proposal("update", change["patch"], "count_correction", 1, change["spans"])
    short = followup.parse(text, fields, vocab, context["facts"], context.get("asked", []))
    if short:
        return Proposal("update", short["patch"], "followup", 1, short["spans"])
    parsed = fragments.parse(text, fields, vocab) or speech.parse(text, fields, vocab)
    if not parsed or not (parsed["patch"] or parsed["dates"]):
        return fallback
    return Proposal("update" if parsed["patch"] else "clarify", parsed["patch"],
                    "compound", 1, parsed["spans"], parsed["dates"])
