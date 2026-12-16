"""Exact customer synonyms for public choices. No code, patterns or actions in data."""
from copy import deepcopy
import re
from unicodedata import normalize

from architecture.profiles.validator import keys, require
from .assistant import Proposal, _AMBIGUOUS, _WORDS, _public, is_thanks, pause, staff_reason
from ..core.common import Conflict, digest
from .fragments import parse
from .speech import parse as spoken
from .language import _MONTH, _WORDS as NUMBERS, extract

# Keep field assignments, questions, amounts, assent and commands out of this vocabulary.
_RESERVED = re.compile(
    r"\b(?:да|нет|не|без|или|если|либо|хочу|кроме|вместо|сколько|как|когда|где|что|какой|какие|куда|"
    r"во сколько|кайда|качан|нуж\w*|измен\w*|исправ\w*|поменя\w*|подтверж\w*|соглас\w*|отправ\w*|"
    r"отмен\w*|брон\w*|скид\w*|цен\w*|стоим\w*|налич\w*|бесплат\w*|оплат\w*|оператор\w*|менеджер\w*|"
    r"подтверд\w*|спиш\w*|спис\w*|сним\w*|верн\w*|возврат\w*|деньг\w*|средств\w*|есть|ли|"
    r"yes|no|not|or|if|when|where|how|what|confirm|cancel|price|discount|free|send|book|agent|charge|refund)\b", re.I)


def canonical(text):
    return " ".join(normalize("NFKC", text).casefold().split())


def options(profile):
    private = set(profile.get("private", []))
    return {f["id"]: f["values"] for f in profile["fields"]
            if f["type"] == "choice" and _public(f, private)
            and not (profile["schema_version"] == 1 and f["id"].startswith("custom_"))}


def vocabulary(entries, base=None):
    """Only explicit opt-in extends the grammar of the pinned version."""
    inline = [item for item in entries or () if item.get("in_message")]
    if not inline:
        return base
    result = deepcopy(base) if base else {
        "fields": {}, "fillers": ["нужен", "нужна", "нужно", "хочу", "и", "пожалуйста", "здравствуйте"]}
    for item in inline:
        terms = result["fields"].setdefault(item["field"], {})
        terms.setdefault("aliases", {})[canonical(item["phrase"])] = item["value"]
    return result


def _check_inline(word, base, previous, path):
    reserved = set(NUMBERS) | set(_MONTH) | {"да", "нет", "с", "в", "по", "для", "от", "до",
        "гость", "гостей", "человек", "пожалуйста", "нужно", "спасибо", "здравствуйте", "и",
        "дата", "дети", "ребенок", "ребёнок", "детей", "сегодня", "завтра", "теперь"}
    if base:
        reserved.update(base["fillers"])
        for terms in base["fields"].values():
            for kind in ("aliases", "prefixes", "units"):
                reserved.update(terms.get(kind, ()))
    tokens = set(re.split(r"[ -]", word))
    require(not tokens.intersection(reserved), path + ".ambiguous_words")
    require(not any(word.startswith(other+" ") or other.startswith(word+" ")
                    for other in previous), path + ".ambiguous_prefix")


def validate(profile, entries, lexicon=None):
    require(type(entries) is list and len(entries) <= 100, "phrases")
    allowed = options(profile)
    used = {canonical(word) for field in profile["fields"]
            for word in [field["id"], field["title"], *field.get("values", [])]}
    inline = []
    for index, entry in enumerate(entries):
        name = f"phrases[{index}]"
        require(type(entry) is dict, name)
        expected = {"phrase", "field", "value"}
        keys(entry, expected | ({"in_message"} if "in_message" in entry else set()), name)
        require(type(entry.get("in_message", False)) is bool, name + ".in_message")
        key, value, phrase = (entry[k] for k in ("field", "value", "phrase"))
        require(type(key) is str and key in allowed and type(value) is str and value in allowed[key],
                name + ".choice")
        require(type(phrase) is str and 2 <= len(phrase) <= 64 and phrase.strip() == phrase,
                name + ".phrase")
        word = canonical(phrase)
        require(re.fullmatch(r"[^\W\d_]+(?:[ -][^\W\d_]+){0,5}", word)
                and not _RESERVED.search(word) and not staff_reason(word) and not is_thanks(word) and not pause(word),
                name + ".reserved")
        require(word not in used and word not in {"true", "false", *_WORDS}
                and not _AMBIGUOUS.search(word)
                and not extract(phrase, profile["fields"], lexicon, None)
                and not extract(word, profile["fields"], lexicon, None),
                name + ".conflict")
        if entry.get("in_message"):
            _check_inline(word, lexicon, inline, name)
            inline.append(word)
        used.add(word)
    if inline:
        # Check the final grammar in both declaration orders. A trailing period
        # must not turn an exact choice into a different embedded choice.
        combined = vocabulary(entries, lexicon)
        for index, entry in enumerate(entries):
            word = canonical(entry["phrase"])
            result = parse(word, profile["fields"], combined) or spoken(word, profile["fields"], combined)
            expected = {entry["field"]: entry["value"]}
            require((not result and not entry.get("in_message"))
                    or (result and result["patch"] == expected and not result["dates"]),
                    f"phrases[{index}].conflict")


def interpret(entries, text):
    if not entries or len(text) > 128 or staff_reason(text) or is_thanks(text) or pause(text):
        return None
    word = canonical(text)
    for entry in entries:
        if canonical(entry["phrase"]) == word:
            key = entry["field"]
            return Proposal("update", {key: entry["value"]}, "profile_phrase", 0,
                            {key: (len(text) - len(text.lstrip()), len(text.rstrip()))})
    return None


def rehearse(obj, data, service):
    """Dry run of this optional layer. No server action or paid inference."""
    keys(data, ("action", "revision", "phrases", "examples"), "rehearse")
    if type(data["revision"]) is not int or data["revision"] != obj.draft_revision:
        raise Conflict("stale_draft")
    examples = data["examples"]
    require(type(examples) is list and 1 <= len(examples) <= 50, "examples")
    candidate = {**obj.draft, "phrases": data["phrases"]}
    service.validate(obj.code, candidate)

    def detect(entries, text):
        proposal = interpret(entries, text)
        if proposal:
            return proposal.patch
        if any(entry.get("in_message") for entry in entries or ()):
            profile = obj.draft["profile"]
            base = service.language(profile) if hasattr(service, "language") else None
            combined = vocabulary(entries, base)
            result = parse(text, profile["fields"], combined) or spoken(text, profile["fields"], combined)
            if result:
                aliases = {(e["field"], canonical(e["phrase"])) for e in entries if e.get("in_message")}
                for key, (start, end) in result["spans"].items():
                    if (key, canonical(text[start:end])) in aliases:
                        return result["patch"]
        return None

    results = []
    for text in examples:
        require(type(text) is str and text.strip() and len(text) <= 500, "example")
        results.append({"before": detect(obj.draft.get("phrases"), text),
                        "after": detect(candidate["phrases"], text)})
    return {"simulation": True, "revision": obj.draft_revision, "options": options(candidate["profile"]),
            "config": candidate, "digest": digest(candidate), "results": results}
