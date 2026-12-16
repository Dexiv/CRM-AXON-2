"""Short, approved answers. Editions are live, immutable and scoped to one business profile."""
from datetime import date
import re
import unicodedata

from django.core.exceptions import PermissionDenied
from django.db import connection
from django.utils import timezone

from architecture.profiles.validator import keys, require
from .core.common import Conflict, digest
from .core.instructions import public_field
from .models import Audit, KnowledgeEdition, Membership, Profile


# Editorial guardrails. Review by an authorized publisher is still mandatory.
_RESERVED = re.compile(
    r"[%$€₽£¥]|(?:^|\W)(?:цен\w*|стоим\w*|стоит|скид\w*|тариф\w*|налич\w*|свобод\w*|"
    r"мест[ао]?|брон\w*|заброни\w*|подтверж\w*|остат\w*|оплат\w*|сумм\w*|сом\w*|руб\w*|"
    r"статус\w*|доступн\w*|бесплат\w*|акци\w*|парол\w*|игнор\w*|инструкц\w*|"
    r"записан\w*|записал\w*|тысяч\w*|миллион\w*|стои[тм]\w*|номер\w*|продан\w*|"
    r"есть|подтверд\w*|выдан\w*|платн\w*|занят\w*|зарегистр\w*|куплен\w*|"
    r"price\w*|cost\w*|free|availability|available|discount\w*|in stock|book\w*|confirmed|"
    r"paid|payment|status|password|ignore|instructions|usd|kgs|rub|баасы|арзандатуу|бош)(?!\w)", re.I)
_TIME = re.compile(r"(?<!\w)(?:[01]?\d|2[0-3]):[0-5]\d(?!\w)")


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().replace("ё", "е").split()).strip(" !?.")


def checked(value, limit):
    require(type(value) is str and value.strip() == value and 0 < len(value) <= limit
            and all(c.isprintable() for c in value), "text")
    return value


_QUESTION = re.compile(
    r"(?:как|где|когда|во сколько|какой|какие|что|куда|how|where|when|what|кайда|качан)\s+\S", re.I)
_STAFF = re.compile(r"\b(?:оператор\w*|менеджер\w*|сотрудник\w*|специалист\w*|"
                    r"человек\w*|operator|agent|manager|human)\b", re.I)


def _safe_question(question):
    return (not re.search(r"[\d:=;]", question) and not _STAFF.search(question)
            and not _RESERVED.search(question))


def static_question(question):
    return _QUESTION.match(question) and _safe_question(question)


def _public_copy(text):
    # Reuse the privacy and protected-field checks for public profile labels.
    return public_field({"id": "faq", "title": text}, ())


def _reviewed_question(text):
    """A single explicitly marked question. Never infer topic from its first word."""
    phrase = unicodedata.normalize("NFKC", text).strip()
    if not 2 <= len(phrase) <= 240 or not phrase.endswith("?"):
        return False
    body = phrase[:-1]
    return (all(ch.isalpha() or ch in " '-’" or unicodedata.category(ch).startswith("M")
                for ch in body)
            and sum(any(ch.isalpha() for ch in word) for word in body.split()) >= 2
            and _safe_question(normalize(body)) and _public_copy(body))


def static_answer(answer):
    return (answer and len(answer.encode()) <= 1000 and not _RESERVED.search(answer)
            and not re.search(r"[\d<>@]|://", _TIME.sub("", answer)))


def validate(entries):
    require(type(entries) is list and len(entries) <= 100, "entries")
    used, phrases = set(), set()
    for entry in entries:
        schema = {"key", "questions", "answer", "source", "valid_from", "valid_until"}
        if type(entry) is dict and "reviewed_questions" in entry:
            schema.add("reviewed_questions")
        keys(entry, schema, "entry")
        key = checked(entry["key"], 64)
        require(re.fullmatch(r"[a-z][a-z0-9_-]*", key) and key not in used, "entry_key")
        used.add(key)
        start, stop = (checked(entry[k], 10) for k in ("valid_from", "valid_until"))
        require(all(date.fromisoformat(v).isoformat() == v for v in (start, stop)) and start <= stop, "dates")
        questions, reviewed = entry["questions"], entry.get("reviewed_questions", [])
        require(type(questions) is list and type(reviewed) is list
                and 1 <= len(questions) + len(reviewed) <= 20, "questions")
        for phrase in questions:
            question = normalize(checked(phrase, 240))
            require(question not in phrases and static_question(question), "unsafe_or_duplicate_question")
            phrases.add(question)
        for phrase in reviewed:
            question = normalize(checked(phrase, 240))
            require(question not in phrases and _reviewed_question(phrase), "unsafe_or_duplicate_question")
            phrases.add(question)
        answer = normalize(checked(entry["answer"], 1000))
        require(len(entry["answer"].encode()) <= 1000 and static_answer(answer)
                and (not reviewed or _public_copy(answer)), "unsafe_answer")
        checked(entry["source"], 160)  # internal provenance, never sent to visitors or models


def match(entries, text, today):
    phrase = normalize(text)
    legacy = static_question(phrase)
    # Legacy forms already accept terminal punctuation variants, including
    # the stripped form used by mixed_answer. Other phrases must keep the '?'.
    reviewed = _reviewed_question(phrase + "?" if legacy else text)
    if not legacy and not reviewed:
        return None
    for entry in entries:
        if not entry["valid_from"] <= today <= entry["valid_until"]:
            continue
        original = legacy and any(phrase == normalize(q) for q in entry["questions"])
        if original or (reviewed and any(phrase == normalize(q) for q in entry.get("reviewed_questions", ()))):
            answer = normalize(entry["answer"])
            if (len(entry["answer"].encode()) <= 1000 and static_answer(answer)
                    and (not entry.get("reviewed_questions") or _public_copy(answer))):
                return entry
            return None
    return None


def lookup(chat, text):
    phrase = normalize(text)
    if not (static_question(phrase) or _reviewed_question(text)) or any(
            phrase == normalize(choice)
            for field in chat.version.config["profile"]["fields"] for choice in field.get("values", ())):
        return None
    # Publication takes FOR UPDATE. Do not carry the read lock across model/network calls.
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM axon_profile WHERE tenant_id=%s AND id=%s FOR SHARE",
                       [chat.tenant_id, chat.version.profile_id])
        if not cursor.fetchone():
            return None
    edition = KnowledgeEdition.objects.filter(tenant_id=chat.tenant_id,
        profile_id=chat.version.profile_id).order_by("-number").first()
    if edition is None:
        return None
    item = match(edition.entries, text, timezone.localdate().isoformat())
    if item:
        return (item["answer"], {"key": item["key"], "edition": str(edition.pk),
                                 "number": edition.number, "digest": edition.digest})
    return None


def mixed_answer(chat, text, spans):
    """One independent FAQ clause beside fully evidenced fields, also on delivery."""
    if (type(text) is not str or not 0 < len(text) <= 8000 or "\0" in text
            or type(spans) is not dict or not spans):
        return None
    # Audit JSON has lists instead of tuples. A shared period may justify two dates.
    intervals = set()
    for span in spans.values():
        if (type(span) not in (tuple, list) or len(span) != 2
                or any(type(n) is not int for n in span) or not 0 <= span[0] < span[1] <= len(text)):
            return None
        intervals.add(tuple(span))

    # Leave a marker at each quote. Deleting a quote could splice two unrelated
    # fragments into an approved question. A quote cannot swallow another clause.
    parts, cursor = [], 0
    for start, end in sorted(intervals):
        quote = text[start:end]
        if (start < cursor or not quote.strip() or static_question(normalize(quote))
                or _STAFF.search(normalize(quote)) or re.search(r"[?!？;\r\n]|\.(?!\d)", quote)):
            return None
        parts.extend((text[cursor:start], "\0"))
        cursor = end
    parts.append(text[cursor:])
    marked = "".join(parts)
    if re.search(r"\0[ ,\t]*[?？]|[?？][?？]", marked):
        return None
    question = None
    clauses = re.split(r"([?!？;\r\n]|\.(?=\s|$))", marked)
    for i in range(0, len(clauses), 2):
        clause = clauses[i]
        if "\0" in clause:
            if clause.strip("\0 ,\t"):
                return None
        elif clause.strip():
            if question is not None or len(clause.strip()) > 240:
                return None
            question = clause.strip()
            if (i + 1 < len(clauses) and clauses[i + 1] in ("?", "？")
                    and not static_question(normalize(question))):
                question += "?"
    # Reuse the publication lock, choice collision check, date and profile scope.
    return lookup(chat, question) if question else None


def edit(tenant, actor, code, data, *, read=False, number=None):
    profiles = Profile.objects.filter(tenant=tenant, code=code)
    action = data.get("action")
    profile = (profiles if read or action == "preview" else profiles.select_for_update()).get()
    if not Membership.objects.filter(tenant=tenant, pk=actor.pk, role="admin", enabled=True,
                                     user__is_active=True).exists():
        raise PermissionDenied
    history = KnowledgeEdition.objects.filter(tenant=tenant, profile=profile).order_by("-number")
    latest = history.first()
    revision = latest.number if latest else 0
    if read:
        selected = latest if number is None else history.get(number=number)
        return {"revision": revision, "selected": selected.number if selected else 0,
                "entries": selected.entries if selected else [],
                "history": list(history.values("number", "digest", "published_by_id", "created_at")[:50])}
    if action == "preview":
        keys(data, ("action", "questions", "entries"), "preview")
        validate(data["entries"])
        questions = data["questions"]
        require(type(questions) is list and len(questions) <= 50, "questions")
        today = timezone.localdate().isoformat()
        items = [match(data["entries"], checked(q, 240), today) for q in questions]
        return {"revision": revision, "date": today, "digest": digest(data["entries"]),
                "results": [{"key": item["key"], "answer": item["answer"]} if item else None for item in items]}
    require(action in ("publish", "rollback"), "action")
    keys(data, ("action", "revision", "entries" if action == "publish" else "number"), "publication")
    require(type(data["revision"]) is int, "revision")
    if data["revision"] != revision:
        raise Conflict("stale_knowledge")
    if action == "rollback":
        require(type(data["number"]) is int and 0 < data["number"] < revision, "rollback_number")
        entries = history.get(number=data["number"]).entries
    else:
        entries = data["entries"]
    validate(entries)
    checksum = digest(entries)
    if latest and latest.digest == checksum:
        raise Conflict("unchanged_knowledge")
    row = KnowledgeEdition.objects.create(tenant=tenant, profile=profile, number=revision + 1,
                                           published_by=actor, entries=entries, digest=checksum)
    result = {"profile": code, "revision": row.number, "digest": checksum, "restored": data.get("number")}
    Audit.objects.create(tenant=tenant, actor=actor, topic="knowledge.published", payload=result)
    return result
