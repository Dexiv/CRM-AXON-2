"""Model-first interpretation. No industry identifiers, word lists, ORM or write access."""
from copy import deepcopy
from dataclasses import replace
from datetime import date
import re

from . import cardinals, guide_resolution, topic_review
from .evidence import broad_choice, competing_options, complete_quantity_clause, consistent_option, whole_number
from .evidence import complete_withdrawal
from .instructions import public_field
from .process import valid
from .proposal import CoverageGap, DisputedField, MisplacedGuide, Proposal, UnquotedEvidence, VerifiedAdditions, VerifiedSupplement
from .validation_trace import note, validation_code

_SHORT_INTEGER = re.compile(r"\s*[+-]?\d+[.!]?\s*")
# Punctuation cannot supply a field name. Keep the narrower affirmative
# spelling above for the decision to skip verification before a price.
_BARE_INTEGER = re.compile(r"[^\w]*\d+[^\w]*")
_YEAR = re.compile(r"(?<!\d)\d{4}(?!\d)")
_DAY = re.compile(r"(?<![\d:])\d{1,2}(?![\d:])")
_CALENDAR = re.compile(
    r"(?<!\d)(?:(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})"
    r"|(?P<local_day>\d{1,2})(?P<sep>[./])(?P<local_month>\d{1,2})"
    r"(?:(?P=sep)(?P<local_year>\d{4}))?)(?!\d)")
_RANGE_START = re.compile(r"(?<![\d./-])(\d{1,2})\s*[-–—]\s*$")
_CLOCK = re.compile(r"(?<![\d:+-])(\d{1,2}):([0-5]\d)(?::([0-5]\d))?\s*"
                    r"(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)(?![\d:])")


def packet(text, context, guidance, today, origin, clarification=None):
    specs = {s["id"]: {k: v for k, v in s.items() if k in
             ("id", "type", "title", "values", "min", "max", "max_length")}
             for s in context["fields"] if public_field(s, context["private"])}
    missing = [key for key in context["missing"] if key in specs]
    asked = [key for key in context["asked"] if key in missing]
    for key, codes in guidance.get("codes", {}).items():
        if key in specs:
            specs[key]["codes"] = list(codes)
    for key, limits in guidance.get("integer_lists", {}).items():
        if key in specs and specs[key]["type"] == "text":
            specs[key]["integer_list"] = dict(limits)
    result = {
        "text": text, "fields": list(specs.values()), "missing": missing, "asked": asked,
        "facts": {k: v for k, v in context["facts"].items() if k in specs and valid(specs[k], v)},
        "instructions": guidance.get("instructions", ""),
        "field_guidance": {k: v for k, v in guidance.get("field_guidance", {}).items() if k in specs},
        "origin": origin.get("summary", "")[:1000] if origin.get("status") == "approved" else "",
        "today": today.isoformat(), "error": "",
    }
    if clarification and asked == [clarification["asked"]]:
        result["clarification"] = clarification
    return result


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unresolved_period(text, proposal, calendar, *, has_offer=False):
    """Could part of a period be missing even though two readers agreed?

    Mask only accounted digits. A wide excerpt for a choice or a quantity
    cannot consume a separate date. Never infer the omitted value here.
    """
    accounted = {}
    for key, (start, end) in proposal.spans.items():
        excerpt = text[start:end]
        value = proposal.patch[key]
        if key in calendar:
            if value is not None and key not in proposal.period and not _CALENDAR.search(excerpt):
                supported = {date.fromisoformat(proposal.patch[k][:10]).day for k in calendar
                             if proposal.patch.get(k) and proposal.spans.get(k) == (start, end)}
                if any(int(day) not in supported for day in _DAY.findall(excerpt)):
                    return True
        elif re.findall(r"\d+", excerpt) != re.findall(r"\d+", str(value)):
            continue
        accounted[key] = (start, end)
    remaining = uncovered(text, accounted)
    if _CALENDAR.search(remaining):
        return True
    days = [day for day in _DAY.findall(remaining) if 1 <= int(day) <= 31]
    one_boundary = has_offer or _YEAR.search(remaining) or not proposal.patch.keys().isdisjoint(calendar)
    return len(days) >= (1 if one_boundary else 2)


def _calendar_evidence(packet, start, end, dates):
    """Bind numeric dates to their original positions, including a shared range quote."""
    days = set(dates.values())
    text = packet["text"]
    years = set(_YEAR.findall(text))
    require(all(day.isoformat()[:4] in years for day in days), "missing_year")
    fragment = text[start:end].strip()
    if _YEAR.fullmatch(fragment):
        # A year clipped out of a new date cannot reauthorize a previous period.
        require(years == {fragment} and not _CALENDAR.search(text), "ambiguous_year")
        prior = packet.get("clarification")
        require(prior and packet["asked"] == [prior["asked"]] and prior["asked"] in dates
                and len(dates) <= 2, "unbound_year")
        text = prior["text"]
        start, end = 0, len(text)

    # Scan the original message. An excerpt such as "12" must still be bound
    # to January in "12.01.2027", even if both model calls omitted the month.
    candidates = set()
    for match in _CALENDAR.finditer(text):
        # In a compact numeric range (8–12.02), the month belongs to both days.
        initial = match["local_day"] and _RANGE_START.search(text, max(0, match.start() - 24), match.start())
        include_first = initial and initial.start() < end and start < initial.end(1)
        include_last = match.end() > start and match.start() < end
        if not include_first and not include_last:
            continue
        year = match["year"] or match["local_year"]
        month = int(match["month"] or match["local_month"])
        require(year or len(years) == 1, "ambiguous_year")
        resolved_year = int(year or next(iter(years)))
        if include_first:
            require(start <= initial.start() and initial.end(1) <= end, "partial_date")
            candidates.add(date(resolved_year, month, int(initial[1])))
        if include_last:
            part = "day" if match["day"] else "local_day"
            require(start <= match.start(part) and match.end(part) <= end, "partial_date")
            candidates.add(date(resolved_year, month, int(match[part])))
    if candidates:
        require(days == candidates, "date_conflict")
    else:
        # Textual months remain a language-model task. Do not accept a digit
        # sliced out of a different day, year or clock time as the day.
        numbers = {int(m[0]) for m in _DAY.finditer(text) if start <= m.start() and m.end() <= end}
        require(all(day.day in numbers for day in days), "unverified_day")


def _clock_evidence(raw, evidence):
    # No implicit local timezone or midnight default for a datetime field.
    clocks = _CLOCK.findall(evidence)
    require(len(clocks) == 1, "unverified_time")
    hour, minute, second, offset = clocks[0]
    clock = f"{int(hour):02}:{minute}:{second or '00'}{offset}"
    require(raw[11:].replace("Z", "+00:00") == clock.replace("Z", "+00:00"), "time_conflict")


_BOUNDARY = re.compile(r"[\r\n?!？！;]|\.(?=\s|$)")


def _isolated_number(text, start, end):
    """A separate question cannot supply a label for a standalone number."""
    left = 0
    for right in [*(m.start() for m in _BOUNDARY.finditer(text)), len(text)]:
        if left < end and right > start and _BARE_INTEGER.fullmatch(text[left:right]):
            return True
        left = right + 1
    return False


def _integer_list(spec, raw, evidence, packet, *, initial_list=False):
    """One complete, ordered replacement. Never synthesize entries from old facts."""
    limits = spec["integer_list"]
    if raw in spec.get("codes", ()):
        require(any(c.isalpha() for c in evidence) and not any(c.isnumeric() for c in evidence),
                "list_code_conflict")
        return raw
    parts = raw.split(",")
    require(len(parts) <= limits["max_items"] and all(
        re.fullmatch(r"(?:0|[1-9][0-9]{0,9})", part)
        and limits["min"] <= int(part) <= limits["max"] for part in parts), "bad_integer_list")
    text = packet["text"]
    offset = text.index(evidence)
    numbers = list(re.finditer(r"\d+", evidence))
    if initial_list and not numbers and len(parts) == 1:
        # A spoken attribute in a multi-field intake needs two complete readings.
        # The vocabulary can veto an extraction, never supply a missing value.
        stop = offset + len(evidence)
        require(cardinals.magnitudes(evidence) == [int(raw)]
                and not any(c.isnumeric() for c in evidence)
                and (not offset or not text[offset - 1].isalnum())
                and (stop == len(text) or not text[stop].isalnum())
                and whole_number(text, offset, stop), "list_evidence_conflict")
        return raw
    if not numbers and len(parts)==1 and packet["asked"]==[spec["id"]] and spec["id"] not in packet["facts"]:
        # A short answer to exactly one pending list field may spell the
        # single value in words. Never fill part of a list or overwrite it.
        # Whole-answer fallback for transports without semantic role verification.
        sentence=text.strip().rstrip(".!").strip()
        require(sentence==evidence.strip().rstrip(".!").strip() and
                1<=len(sentence.split())<=4 and all(part.isalpha() for part in sentence.split()),
                "list_evidence_conflict")
        return raw
    require([m[0] for m in numbers] == parts, "list_evidence_conflict")
    for match in numbers:
        start, end = offset + match.start(), offset + match.end()
        require((not start or not text[start - 1].isalnum())
                and (end == len(text) or not text[end].isalnum())
                and whole_number(text, start, end), "partial_number")
    # A comma-separated continuation outside the quote is a truncated list.
    left, right = offset + numbers[0].start(), offset + numbers[-1].end()
    require(not re.search(r"\d\s*[,;]\s*$", text[:left])
            and not re.match(r"\s*[,;]\s*\d", text[right:]), "list_evidence_conflict")
    if _isolated_number(text, left, right):
        require(packet["asked"] == [spec["id"]], "unbound_number")
    return raw


def normalize(spec, raw, evidence, packet, *, initial_list=False):
    kind = spec["type"]
    if kind == "number":
        require(re.fullmatch(r"-?(?:0|[1-9][0-9]{0,9})", raw), "bad_integer")
        value = int(raw)
        digits = re.findall(r"[+-]?\d+(?:[.,]\d+)?", evidence)
        if digits:
            require(digits == [raw], "numeric_conflict")
        else:
            require(any(c.isalpha() for c in evidence), "missing_number_evidence")
    elif kind == "boolean":
        require(raw in ("true", "false"), "bad_boolean")
        value = raw == "true"
    elif kind == "datetime":
        value = raw
        _clock_evidence(raw, evidence)
    elif kind == "text" and "integer_list" in spec:
        value = _integer_list(spec, raw, evidence, packet, initial_list=initial_list)
    else:
        value = raw
        if kind == "text":
            require(raw in evidence or raw in spec.get("codes", ()), "invented_text")
    require(valid(spec, value), "invalid_field_value")
    return value


def _check_list_codes(packet, specs, patch, spans):
    # An absence code supported by a clipped negative can hide a later value.
    # Other fields have their own independently validated numeric spans.
    codes = [k for k in patch if "integer_list" in specs[k] and patch[k] in specs[k].get("codes", ())]
    if not codes:
        return
    text = packet["text"]
    extra = [m for m in re.finditer(r"\d+", text)
             if not any(patch[k] is not None and a <= m.start() and m.end() <= b
                        for k, (a, b) in spans.items())]
    if not extra:
        return
    # A pending, yearless period in a separate leading clause remains available
    # to the calendar clarification. It cannot by itself authorize a quote.
    pending = [k for k in packet["missing"] if specs[k]["type"] == "date" and k not in patch]
    require(len(pending) >= 2 and len(extra) == 2
            and all(len(m[0]) <= 2 and 1 <= int(m[0]) <= 31 for m in extra)
            and re.search(r"[,;\n]", text[extra[-1].end():min(spans[k][0] for k in codes)]),
            "list_code_conflict")


def dismissal_target(packet):
    """Only a pending public clarification can be set aside. Never edit a stored period."""
    prior = packet.get("clarification")
    if not prior or packet["asked"] != [prior["asked"]]:
        return ""
    key = prior["asked"]
    fields = {f["id"]: f["type"] for f in packet["fields"]}
    if key not in fields or key in packet["facts"]:
        return ""
    calendar = {k for k, kind in fields.items() if kind in ("date", "datetime")}
    if key in calendar and calendar.intersection(packet["facts"]):
        return ""
    return key


def dismissal_evidence(packet, result):
    """The withdrawal must be separate from all additions, in the current message."""
    text = packet["text"]
    residue = uncovered(text, result.spans)
    require(any(c.isalpha() for c in residue) and not any(c.isnumeric() for c in residue)
            and not any(c in text for c in "?？؟") and accounted_numbers(text, result), "invalid_change")
    require(not broad_choice(text, packet["fields"], result)
            and not any(competing_options(f, text) for f in packet["fields"]), "option_conflict")
    return "".join(c for c in residue if c.isalnum())


def checked(packet, answer, attempt, *, partial=False, preview=False):
    require(type(answer) is dict and answer.keys() == {"changes", "ask", "intent"}, "bad_response")
    intent, changes, ask = answer["intent"], answer["changes"], answer["ask"]
    dismissed = ""
    if intent == "dismiss":
        dismissed = dismissal_target(packet)
        require(dismissed and dismissed in packet["missing"] and ask == "" and not partial,
                "invalid_question")
        intent = "update" if changes else "clarify"
    if intent == "supplement":
        require(len(packet["asked"]) == 1 and ask == "", "invalid_question")
        intent = "update"
    require(intent in ("update", "clarify", "handoff", "acknowledge", "pause", "scope_review"), "invalid_intent")
    require(type(changes) is list and bool(changes) == (intent == "update"), "invalid_changes")
    require(type(ask) is str and (not ask or intent in ("update", "clarify")
                                 and ask in packet["missing"]), "invalid_question")
    if intent == "handoff":
        return Proposal("handoff", {}, "model_handoff", attempt)
    if intent == "scope_review":
        return Proposal("handoff", {}, "case_scope_review", attempt)
    if intent in ("acknowledge", "pause"):
        return Proposal("clarify", {}, "thanks" if intent == "acknowledge" else "pause", attempt)
    specs = {s["id"]: s for s in packet["fields"]}
    text, patch, spans = packet["text"], {}, {}
    calendars = {}
    spoken = False
    require(len(changes) <= len(specs), "too_many_changes")
    for item in changes:
        require(type(item) is dict and item.keys() == {"field", "value", "evidence"}
                and all(type(item[k]) is str and item[k].strip() for k in ("field", "evidence")),
                "invalid_change")
        key, raw, evidence = item["field"], item["value"], item["evidence"]
        require(raw is None or (type(raw) is str and raw.strip()), "invalid_change")
        require(key in specs and key not in patch and key != ask, "invalid_field")
        start = text.find(evidence)
        end = start + len(evidence)
        require(start >= 0 and text.rfind(evidence) == start, "ambiguous_evidence")
        spec = specs[key]
        for other, (left, right) in spans.items():
            if start < right and end > left:
                require(raw is not None and patch[other] is not None
                        and spec["type"] == specs[other]["type"] == "date"
                        and type(raw) is str and not raw.startswith("@")
                        and not str(patch[other]).startswith("@")
                        and (start, end) == (left, right), "overlap")
        spans[key] = (start, end)
        if raw is None:
            require(answer["intent"] == "update" and packet["facts"].get(key) is not None and key not in packet["missing"]
                    and any(c.isalpha() for c in evidence)
                    and evidence.strip().casefold() != str(packet["facts"][key]).strip().casefold(),
                    "invalid_change")
            patch[key] = None
            continue
        bare_integer = _isolated_number(text, start, end)
        require(consistent_option(spec, raw, text, start, end), "option_conflict")
        if spec["type"] == "number":
            require(whole_number(text, start, end), "partial_number")
            require(not re.search(r"(?:[\w+\-−]|\d[.,])\Z", text[:start])
                    and not re.match(r"(?:\d|[%]|[.,]\d)", text[end:]), "partial_number")
            if bare_integer:
                require(packet["asked"] == [key] and sum(
                    bool(_BARE_INTEGER.fullmatch(line)) for line in _BOUNDARY.split(text)) == 1, "unbound_number")
            if len(changes) == 1 and not partial:
                require(complete_quantity_clause(text, start, end), "incomplete_quantity_clause")
        if spec["type"] == "text" and bare_integer and packet["asked"]:
            require(packet["asked"] == [key], "unbound_number")
        if spec["type"]=="date" and type(raw) is str and raw.startswith("@"):
            cfg=packet.get("calendar",{})
            require(key in (cfg.get("start"),cfg.get("end")) and answer["intent"] in ("update","supplement")
                    and not partial and (not ask or ask in specs and specs[ask]["type"] not in ("date","datetime")
                                         and ask not in packet["facts"] and not specs[ask].get("private")),
                    "invalid_date")
            if packet.get("draft_quote"):
                require(key == cfg["end"] and len(changes) == 1 and not ask
                        and {cfg["start"], cfg["end"]} <= packet["facts"].keys()
                        and re.fullmatch(r"@N[1-9][0-9]?", raw), "invalid_date")
            patch[key]=raw
            continue
        initial_list = False
        if ("integer_list" in spec and raw.isdecimal() and not re.search(r"\d", evidence)
                and len(changes) > 1 and not partial and not preview and attempt <= 2):
            from .initial_read import spoken_context
            initial_list = spoken_context(packet) and answer["intent"] == "update"
            spoken |= initial_list
        patch[key] = normalize(spec, raw, evidence, packet, initial_list=initial_list)
        if spec["type"] in ("date", "datetime"):
            calendars.setdefault((start, end), {})[key] = date.fromisoformat(raw[:10])
    if spoken:
        residual = uncovered(text, spans)
        require(not cardinals.magnitudes(residual) and not any(c.isnumeric() for c in residual),
                "list_evidence_conflict")
    for key, value in patch.items():
        if value is None:
            require(complete_withdrawal(text, *spans[key], spans), "incomplete_withdrawal")
    for (start, end), dates in calendars.items():
        _calendar_evidence(packet, start, end, dates)
    # Use a second source of evidence only as a veto, including on the blind reread.
    for item in changes:
        cardinals.check(specs[item["field"]], item["value"], item["evidence"])
    if not partial:
        _check_list_codes(packet, specs, patch, spans)
        if packet.get("calendar"):
            from .relative import parse
            expressions,_=parse(packet,patch,spans,preview=preview)
            if expressions:
                # An optional suggestion about a different missing input must
                # neither discard the period nor override collection policy.
                ask = ""
                # A literal elsewhere may contradict a relative reading. A quote of an
                # unrelated field cannot hide the literal or reclassify it as a duration.
                require(all(any(a<=m.start() and m.end()<=b for a,b in calendars)
                            for m in _CALENDAR.finditer(text)),"date_conflict")
                require(not re.search(r"\d",uncovered(text,spans)),"date_conflict")
    result = Proposal(intent, patch, "model_fields" if patch else "model_clarification",
                      attempt, spans, ask=ask)
    if dismissed:
        require(dismissed not in patch and not patch.keys() & packet["facts"].keys()
                and not calendars and all(v is not None for v in patch.values()), "invalid_change")
        dismissal_evidence(packet, result)
        return replace(result, dismissed=dismissed, reason="dismiss_clarification")
    return result


def full_read_required(packet, changes):
    # Check the whole vocabulary. A first reading can miss a correction
    # entirely while correctly extracting an unrelated field.
    return (any(item["value"] is None or item["field"] == packet.get("recent_guide") for item in changes)
            or any(competing_options(spec, packet["text"]) for spec in packet["fields"]))


class EmptyEvidence(UnquotedEvidence):
    """Lock only the independently valid additions. Never retain the unquoted guess."""


def check_empty_evidence(packet, answer):
    """Signal one recoverable placeholder before the transport rejects empty quotes."""
    if (type(answer) is not dict or answer.get("intent") != "update"
            or type(answer.get("changes")) is not list):
        return
    changes = answer["changes"]
    empty = [item for item in changes if type(item) is dict and item.get("evidence") == ""]
    if not empty:
        return
    require(not packet["error"] and len(empty) == 1 and 1 < len(changes) <= len(packet["fields"]),
            "invalid_change")
    placeholder, = empty
    require(placeholder.keys() == {"field", "value", "evidence"}
            and type(placeholder["value"]) is str and type(placeholder["field"]) is str,
            "invalid_change")
    key = placeholder["field"]
    require(key in packet["missing"] and key not in packet["facts"] and key != answer.get("ask")
            and any(spec["id"] == key for spec in packet["fields"]), "invalid_field")
    retained = [item for item in changes if item is not placeholder]
    result = checked(packet, {**answer, "changes": retained}, 1)
    require(key not in result.patch and not result.patch.keys() & packet["facts"].keys()
            and not full_read_required(packet, retained), "invalid_change")
    raise EmptyEvidence(retained)


def uncertain_changes(packet, changes, priced):
    """Require a separate reading of nonliteral inputs before automatic pricing.

    Generic intake instead shows the draft for mandatory customer review.
    Corrections to existing fields are sensitive for either process.
    """
    if not changes or full_read_required(packet, changes):
        return changes
    risky = []
    kinds = {s["id"]: s["type"] for s in packet["fields"]}
    text = packet["text"].strip()
    # Keep both endpoints together even if only one replaces an existing fact.
    # The verifier must see the date to which the year was actually bound.
    years = [item["field"] for item in changes if kinds[item["field"]] == "date"
             and _YEAR.fullmatch(item["evidence"].strip())]
    for item in changes:
        key, raw, excerpt = (item[k] for k in ("field", "value", "evidence"))
        existing = packet["facts"].get(key)
        stored = str(existing).lower() if type(existing) is bool else str(existing)
        changed = existing is not None and stored != raw
        prompted = packet["asked"] == [key]
        literal = raw == text or (
            kinds[key] == "number" and _SHORT_INTEGER.fullmatch(text) and raw == excerpt.strip())
        # A single word can also be an explicit request about another flag.
        # Require a second reading instead of guessing its meaning by language.
        ambiguous_flag = (kinds[key] == "boolean" and not prompted
                          and (len(text.split()) == 1 or ("\n" in text and len(excerpt.split()) == 1)))
        spoken_list=(raw is not None and raw.isdecimal() and not any(c.isnumeric() for c in excerpt)
                     and any(s["id"]==key and "integer_list" in s for s in packet["fields"]))
        if (changed or ambiguous_flag or spoken_list or (len(years) > 1 and key in years)
                or (priced and not (prompted and literal))):
            risky.append(item)
    return risky


def uncovered(text, spans):
    remaining = list(text)
    for left, right in spans.values():
        remaining[left:right] = " " * (right - left)
    return "".join(remaining)


def accounted_numbers(text, result):
    """A wide excerpt cannot hide another number behind an unrelated value."""
    for key, (left, right) in result.spans.items():
        digits = re.findall(r"\d+", text[left:right])
        if digits and digits != re.findall(r"\d+", str(result.patch[key])):
            return False
    return True


def supplement_candidate(packet, result):
    """Never carry old context on a replacement, unassigned number or question."""
    if (not result.patch or set(result.patch).intersection(packet["asked"])
            or set(result.patch).intersection(packet["facts"])
            or any(v is None for v in result.patch.values())
            or any(mark in packet["text"] for mark in "?？؟")
            or not accounted_numbers(packet["text"], result)):
        return False
    remainder = uncovered(packet["text"], result.spans)
    return any(c.isalpha() for c in remainder) and not any(c.isnumeric() for c in remainder)


def omission_fields(packet):
    """Never let an extra reading finish intake or replace a saved value."""
    if (packet["error"] or packet.get("clarification") or packet["origin"]
            or len(set(packet["missing"]) - packet["facts"].keys()) < 2
            or any(competing_options(s, packet["text"]) for s in packet["fields"])
            or not any(c.isalpha() for c in packet["text"])
            or any(c.isnumeric() or c in "?？؟" for c in packet["text"])):
        return {}
    return {s["id"]: s for s in packet["fields"]
            if s["id"] in packet["missing"] and s["id"] not in packet["facts"]
            and (s["type"] in ("choice", "boolean") or s.get("codes"))}


def reconsider(packet, original, inspect, confirm):
    """A clarification is not evidence. Two fresh, agreeing readings are necessary."""
    eligible = omission_fields(packet)
    if not eligible:
        return original
    note("verification", "omission_check")
    try:
        answer = inspect(deepcopy(packet))
        result = checked(packet, answer, 2)
    except Exception:
        return Proposal("handoff", {}, "verification_failed", 2)
    if result.intent == "clarify":
        note("verification", "omission_empty")
        return original
    if result.intent == "handoff":
        return result
    if (answer["intent"] != "update" or result.ask or len(result.patch) != 1
            or not result.patch.keys() <= eligible.keys()):
        note("verification", "omission_ineligible")
        return original
    key, = result.patch
    value = result.patch[key]
    spec = eligible[key]
    if (value is None or (spec["type"] not in ("choice", "boolean") and value not in spec.get("codes", ()))
            or result.spans[key] != (0, len(packet["text"]))):
        note("verification", "omission_ineligible")
        return original
    note("verification", "omission_candidate", (key,))
    try:
        # Same unmodified packet, no previous guesses and no budget for repair.
        final = confirm(deepcopy(packet))
        agreement = checked(packet, final, 3)
    except Exception:
        return Proposal("handoff", {}, "verification_failed", 3)
    if agreement.intent == "handoff":
        return agreement
    if (final["intent"] != "update" or agreement.ask or agreement.patch != result.patch
            or agreement.spans != result.spans):
        note("verification", "not_confirmed")
        return original
    note("verification", "omission_recovered", (key,))
    return agreement


def _dialogue_intent(packet, answer, attempt, quotation, *, priced, verify_consult, verify_preview,
                     verify_comparison, topic_reader):
    """Route dialogue decisions before any field extraction or citation repair."""
    from . import addressing, alternatives, chat_privacy

    if not isinstance(answer, dict):
        return None
    intent = answer.get("intent")
    if intent == "choose_displayed":
        if (attempt != 1 or not priced or not packet.get("single_option") or not verify_consult
                or answer != dict(intent="choose_displayed", ask="", changes=[])):
            return Proposal("handoff", {}, "invalid_response", attempt)
        try:
            other = verify_consult(deepcopy(packet))
        except Exception:
            return Proposal("handoff", {}, "verification_failed", 2)
        if denial := chat_privacy.veto(other):
            return denial
        if isinstance(other, dict) and other.get("intent") in ("handoff", "scope_review"):
            return Proposal("handoff", {}, "model_handoff", 2)
        return Proposal("clarify", {}, "choose_displayed" if answer == other else "disputed_display", 2)
    if (packet.get("single_option") and attempt == 1 and priced
            and intent == "clarify" and answer.get("changes") == []):
        return Proposal("clarify", {}, "disputed_display", attempt)
    if intent in addressing.INTENTS:
        if "addressing" in packet and (reset := addressing.speaker_change(answer, attempt)):
            return reset
        if attempt != 1 or "addressing" not in packet:
            return Proposal("handoff", {}, "invalid_response", attempt)
        return addressing.proposal(packet, answer, verify_consult)
    if intent in chat_privacy.INTENTS:
        if attempt != 1:
            return Proposal("clarify", {}, "chat_privacy", attempt, privacy_language=answer["intent"].split("_")[-1])
        return chat_privacy.read(deepcopy(packet), answer, verify_consult)
    if intent in alternatives.INTENTS:
        if (attempt != 1 or not priced or not (packet.get("draft_quote") or packet.get("quote_intake"))
                or not packet.get("comparison") or not verify_comparison):
            return Proposal("handoff", {}, "invalid_response", attempt)
        return alternatives.decide(deepcopy(packet), answer, verify_comparison, verify_preview)
    if intent == "compare_duration":
        if packet.get("comparison", {}).get("outside_chat"):
            return Proposal("clarify", {}, "chat_privacy", attempt)
        if (not priced or attempt != 1 or not verify_consult or not packet.get("draft_quote")
                or not packet.get("calendar") or answer.get("ask") != ""):
            return Proposal("handoff", {}, "invalid_response", attempt)
        from .relative import comparison
        return comparison(packet, answer, verify_preview or verify_consult)
    if str(intent).startswith("price_"):
        from .price_dialogue import INTENTS, VARIANTS, read
        if (priced and attempt == 2 and not quotation and packet.get("draft_quote")
                and packet.get("error") == "incomplete_quantity_clause"
                and answer["intent"] in INTENTS and answer.get("changes") == [] and answer.get("ask") == ""):
            # The first reading cited a question as a quantity. A second reading
            # as price discussion may only ask for clarification.
            return Proposal("clarify", {}, "price_discussion", attempt,
                            price_reply=("unclear", answer["intent"].split("_")[-1]))
        if not priced or attempt != 1:
            return Proposal("handoff", {}, "invalid_response", attempt)
        reader = verify_preview if answer["intent"] in VARIANTS else verify_consult
        return read(deepcopy(packet), answer, reader)
    if intent == "withhold":
        if (attempt != 1 or answer.keys() != {"intent", "changes", "ask"} or answer["changes"] != []
                or type(answer["ask"]) is not str or answer["ask"] not in topic_review.anchors(packet)):
            return Proposal("handoff", {}, "invalid_response", attempt)
        pause = Proposal("clarify", {}, "pause", 1, unbind=answer["ask"])
        if not topic_reader:
            return pause
        return topic_review.resolve(packet, pause, topic_reader, refusal=answer["ask"])
    if intent == "consult":
        if attempt != 1 and not (attempt == 2 and packet.get("error") == "misplaced_guide"):
            return Proposal("handoff", {}, "verification_failed", attempt)
        from .consultation import confirm
        return confirm(packet, answer, verify_consult)
    return None


def _review_inputs(packet, answer, attempt, quotation, *, priced, pair_reader, attribute_reader, quantity_reader):
    """A specific proof may finish the first reading. Never use these readers on a repair."""
    if attempt != 1:
        return None
    if pair_reader:
        from . import paired_numbers
        reviewed = paired_numbers.review(packet, answer, pair_reader)
        if reviewed is not None:
            return reviewed
    if attribute_reader:
        from . import attribute_review
        reviewed = attribute_review.review(packet, answer, attribute_reader)
        if reviewed is not None:
            return reviewed
    if priced and quantity_reader and not quotation:
        from . import intake_proof
        reviewed = intake_proof.quantity(packet, answer, quantity_reader)
        if reviewed is not None:
            return reviewed
    return None


def _citation_repair(packet, answer, code):
    """Repair only the evidence. The next answer must match the original change set."""
    if code == "incomplete_withdrawal":
        return True
    if code != "overlap" or answer["intent"] != "update":
        return False
    from .initial_read import eligible
    return (eligible(packet)
            and all(isinstance(c, dict) and type(c.get("field")) is str and type(c.get("value")) is str
                    for c in answer["changes"])
            and any(c.get("field") == spec["id"] and "integer_list" in spec
                    and str(c.get("value")).isdecimal()
                    and not re.search(r"\d", str(c.get("evidence")))
                    for c in answer["changes"] for spec in packet["fields"]))


def _review_clarification(packet, result, *, priced, period_reader, verify_consult,
                          statement_reader, topic_reader, omission_readers):
    """Preserve the precedence of date, price, guidance, topic and omission checks."""
    if period_reader and not result.ask:
        from .period_review import eligible, review
        if eligible(packet):
            return review(packet, result, period_reader)
    if (priced and packet.get("draft_quote") and packet.get("comparison") and verify_consult
            and not result.ask and not packet["missing"] and not packet["asked"]):
        from .price_dialogue import review_uncertain
        return review_uncertain(deepcopy(packet), result, verify_consult)
    if (statement_reader and result.ask in ("", packet.get("recent_guide"))
            and guide_resolution.eligible(packet)):
        return guide_resolution.resolve(packet, result, statement_reader)
    if topic_reader and len(packet["missing"]) == 1 and not result.ask:
        return topic_review.resolve(packet, result, topic_reader)
    if omission_readers:
        return reconsider(packet, result, *omission_readers)
    return None


def _review_scope(packet, answer, result, *, priced, recovering, verify, verify_supplement):
    """Determine which changes must be checked and select their independent reader."""
    # Two new, agreeing full readings even for intake without automatic pricing.
    risky = answer["changes"] if recovering else uncertain_changes(packet, answer["changes"], priced)
    # A switch away from a duration question to another period can be
    # labelled as supplemental. Never use the weaker supplemental path.
    relative = bool(packet.get("calendar")) and any(
        k in (packet["calendar"]["start"], packet["calendar"]["end"]) and str(v).startswith("@")
        for k, v in result.patch.items())
    if relative:
        risky = answer["changes"]
    supplemental = (answer["intent"] == "supplement" and verify_supplement is not None
                    and not relative and supplement_candidate(packet, result))
    reader = verify
    if supplemental:
        risky, reader = answer["changes"], verify_supplement
    return risky, reader, supplemental


def _read_verdict(packet, risky, reader, attempt):
    """Only the first verification may repair a citation without changing values."""
    if attempt == 3 or reader is None:
        note("verification", "verification_budget" if attempt == 3 else "verification_unavailable")
        return False
    try:
        return reader(packet, risky)
    except UnquotedEvidence as exc:
        if attempt == 1 and exc.matches(risky):
            try:
                repair = reader({**packet, "error": exc.feedback}, risky)
                # A disagreement after repair cannot start another clarification cycle.
                return False if isinstance(repair, DisputedField) else repair
            except Exception:
                note("verification", "verification_error")
    except Exception:
        note("verification", "verification_error")
    return False


def _confirm_missing_changes(packet, answer, verdict, reader):
    """A repaired extraction must pass validation and then be confirmed as a whole."""
    candidate = dict(answer, changes=verdict.changes)
    try:
        pending = checked(packet, candidate, 1)
        retry = dict(packet, error="incomplete_read")
        if verdict.literal_choice:
            retry["literal_choice"] = verdict.literal_choice
        if verdict.alternate_span:
            retry.update(error="quantity_binding", alternate_span=verdict.alternate_span)
        if reader(retry, candidate["changes"]) is True:
            return pending, candidate
    except Exception:
        return None
    return None


def _resolve_calendar(packet, answer, result, attempt, *, priced, recovering, risky, verdict):
    """Resolve relative dates only when the complete change set was verified."""
    if packet.get("calendar") and result.patch:
        from .relative import parse
        expressions, values = parse(packet, result.patch, result.spans)
        if expressions:
            if (not priced or not risky or not isinstance(verdict, CoverageGap) and verdict is not True
                    or len(risky) != len(answer["changes"]) or recovering):
                return Proposal("handoff",{}, "verification_failed", attempt)
            patch = {k: v for k, v in result.patch.items() if k not in expressions}
            result = replace(result, patch=patch | values, period=expressions)
    return result


def _verify_changes(packet, answer, result, attempt, *, priced, recovering, verify, verify_supplement):
    """Accept only agreed updates. A verification failure cannot trigger a fresh primary read."""
    risky, reader, supplemental = _review_scope(
        packet, answer, result, priced=priced, recovering=recovering,
        verify=verify, verify_supplement=verify_supplement)
    verdict = False
    if risky:
        verdict = _read_verdict(packet, risky, reader, attempt)
        if (not recovering and isinstance(verdict, DisputedField)
                and (set(result.patch) == {verdict.key} or
                     (packet.get("calendar") and str(result.patch.get(verdict.key)).startswith("@")))
                and verdict.key in packet["missing"] and verdict.key not in packet["facts"]):
            return Proposal("clarify", {}, "disputed_field", attempt, ask=verdict.key)
        if isinstance(verdict, Proposal) and verdict.privacy_language:
            return Proposal("clarify", {}, "chat_privacy", attempt, privacy_language=verdict.privacy_language)
        from .proposal import IncompleteRead
        if (isinstance(verdict, IncompleteRead) and attempt == 1 and priced
                and not result.ask and not supplemental and answer["intent"] == "update"):
            confirmed = _confirm_missing_changes(packet, answer, verdict, reader)
            if confirmed is None:
                return Proposal("handoff", {}, "verification_failed", attempt)
            result, answer = confirmed
            risky, verdict = answer["changes"], True
        from .price_dialogue import DisputedPrice
        if isinstance(verdict, DisputedPrice) and packet.get("draft_quote") and not recovering:
            return Proposal("clarify", {}, "price_discussion", attempt,
                            price_reply=("unclear", verdict.language))
        if isinstance(verdict, VerifiedAdditions):
            # No repeat can refresh evidence, resolve a pending question or overwrite memory.
            if (not priced or recovering or supplemental or answer["intent"] != "update" or result.ask
                    or not verdict.keys or not verdict.keys <= result.patch.keys()
                    or verdict.keys.intersection(packet["facts"])
                    or any(result.patch[k] != packet["facts"].get(k) for k in result.patch.keys() - verdict.keys)):
                return Proposal("handoff", {}, "verification_failed", attempt)
            result = replace(result, patch={k: v for k, v in result.patch.items() if k in verdict.keys},
                             spans={k: v for k, v in result.spans.items() if k in verdict.keys}, coverage_gap=True)
        elif supplemental and isinstance(verdict, VerifiedSupplement):
            result = replace(result, verified_supplement=True)
        elif isinstance(verdict, CoverageGap):
            result = replace(result, coverage_gap=True)
        elif verdict is not True:
            return Proposal("handoff", {}, "verification_failed", attempt)
        elif (len(result.patch) == 1 and not result.ask and packet["asked"]
              and not packet.get("clarification") and not packet.get("draft_quote")):
            key, value = next(iter(result.patch.items()))
            if (value is not None and key in packet["facts"] and packet["facts"][key] != value
                    and key not in packet["asked"]):
                result = replace(result, verified_correction=True)
    return _resolve_calendar(packet, answer, result, attempt, priced=priced, recovering=recovering,
                             risky=risky, verdict=verdict)


def interpret(packet, propose, *, verify=None, priced=False, verify_supplement=None, verify_dismissal=None,
              omission_readers=None, verify_consult=None, statement_reader=None, topic_reader=None,
              period_reader=None, attribute_reader=None, quantity_reader=None, verify_preview=None, verify_comparison=None,
              pair_reader=None):
    """Retry only a rejected value. Never retry an uncertain transport outcome here."""
    quotation = None
    for attempt in range(1, 4):
        try:
            answer = propose(deepcopy(packet))
            # Direct providers may return a raw proposal without transport validation.
            check_empty_evidence(packet, answer)
        except MisplacedGuide as exc:
            if attempt != 1:
                return Proposal("handoff", {}, "invalid_response", attempt)
            if (statement_reader and exc.topic == packet.get("recent_guide")
                    and guide_resolution.eligible(packet)):
                # A valid topic/language reference names the very same public
                # missing field. It can justify a question, never a value.
                fallback = Proposal("clarify", {}, "model_clarification", attempt, ask=exc.topic)
                return guide_resolution.resolve(packet, fallback, statement_reader)
            packet = {**packet, "error": "misplaced_guide"}
            continue
        except UnquotedEvidence as exc:
            if attempt == 1:
                quotation = exc
                packet = {**packet, "error": "empty_evidence" if isinstance(exc, EmptyEvidence)
                          else "evidence_not_found"}
                continue
            return Proposal("handoff", {}, "invalid_response", attempt)
        except Exception:
            return Proposal("handoff", {}, "provider_error", attempt)
        routed = _dialogue_intent(
            packet, answer, attempt, quotation, priced=priced, verify_consult=verify_consult,
            verify_preview=verify_preview, verify_comparison=verify_comparison, topic_reader=topic_reader)
        if routed is not None:
            return routed
        reviewed = _review_inputs(
            packet, answer, attempt, quotation, priced=priced, pair_reader=pair_reader,
            attribute_reader=attribute_reader, quantity_reader=quantity_reader)
        if reviewed is not None:
            return reviewed
        try:
            result = checked(packet, answer, attempt)
        except ValueError as exc:
            # A bounded set of codes only, no arbitrary exception or customer data.
            code = validation_code(exc)
            note("primary", code)
            if isinstance(exc, cardinals.Contradiction):
                if quotation:
                    note("primary", "repair_conflict")
                if (not quotation and answer["intent"] == "update" and len(answer["changes"]) == 1
                        and exc.field in packet["missing"] and exc.field not in packet["facts"]
                        and not packet.get("draft_quote") and not packet.get("clarification")):
                    return Proposal("clarify", {}, "disputed_field", attempt, ask=exc.field)
                return Proposal("handoff", {}, "verification_failed", attempt)
            if attempt == 1 and not quotation and _citation_repair(packet, answer, code):
                quotation = UnquotedEvidence(answer["changes"])
                packet = {**packet, "error": code}
                continue
            if quotation or (isinstance(answer, dict) and answer.get("intent") == "dismiss"):
                return Proposal("handoff", {}, "invalid_response", attempt)
            packet = {**packet, "error": code}
            continue
        if result.intent == "handoff":
            return result
        if (attempt == 1 and priced and verify_comparison and result.reason == "pause"
                and packet.get("draft_quote") and packet.get("comparison", {}).get("pending_options")
                and not packet.get("help_offered") and not quotation):
            from . import alternatives
            return alternatives.pending_after_pause(deepcopy(packet), verify_comparison, result)
        recovering = isinstance(quotation, EmptyEvidence)
        if quotation and (not quotation.matches(answer["changes"])
                          or (recovering and answer["intent"] != "update")):
            note("primary", "repair_conflict")
            return Proposal("handoff", {}, "verification_failed", attempt)
        if result.dismissed:
            # A dismissal, including one with no new fields, requires two complete
            # readings. Never switch intent during repair or vote on a disagreement.
            if attempt == 1 and verify_dismissal is not None:
                try:
                    if verify_dismissal(packet, answer["changes"]) is True:
                        return result
                except Exception:
                    note("verification", "verification_error")
            return Proposal("handoff", {}, "verification_failed", attempt)
        if attempt == 1 and result.reason == "model_clarification" and answer["intent"] == "clarify":
            reviewed = _review_clarification(
                packet, result, priced=priced, period_reader=period_reader, verify_consult=verify_consult,
                statement_reader=statement_reader, topic_reader=topic_reader, omission_readers=omission_readers)
            if reviewed is not None:
                return reviewed
        return _verify_changes(packet, answer, result, attempt, priced=priced, recovering=recovering,
                               verify=verify, verify_supplement=verify_supplement)
    return Proposal("handoff", {}, "invalid_response", 3)

