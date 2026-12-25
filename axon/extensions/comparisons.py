"""A bounded per-offer notebook of uncommitted configurations, without cached prices."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from django.utils import timezone

from architecture.profiles.validator import require, valid_value
from .. import aftercare_state, studio
from ..models import Offer
from ..core.common import Conflict, digest
from ..core.reply_style import amount
from . import hotel_voice, sales

LIMIT = 3
KEY = "comparisons"
# Only adapter-owned dimensions may participate in a what-if calculation.
DIMENSIONS = {"exely": ("adults", "children_ages", "rooms"), "sport": ("participants",)}


def _eligible(turn):
    return (turn.case.stage == "offered" and turn.chat.mode == "auto" and not turn.external_channel
            and not turn.reply_event and not turn.origin and not turn.simulator
            and not any(turn.case.focus.get(k) for k in ("recheck", "required_choice", "pending_rate")))


def _anchor(turn):
    return dict(offer=str(turn.state.offer_id), epoch=turn.chat.epoch,
                case=str(turn.case.pk), version=str(turn.chat.version_id),
                revision=turn.state.seq, source=turn.source_key())


def _view(turn, current, public):
    calc = current["calculation"]
    keys = DIMENSIONS[turn.profile["adapter"]]
    specs = {s["id"]: s for s in public if not s.get("private")}
    require(set(keys) <= specs.keys(), "comparison_fields")
    original = ({"participants": calc["quantity"]} if calc["unit"] == "participant"
                else {k: calc[k] for k in keys})
    options = {"original": original}
    fields = list(keys)
    lengths = {}
    if "nights" in calc:
        require("check_out" in specs and "check_in" in specs, "comparison_fields")
        lengths["original"] = calc["nights"]
        fields.append("check_out")
        if "guest_count" in specs:
            fields.append("guest_count")
    record = turn.case.focus.get(KEY, {})
    if record.get("anchor") != _anchor(turn):
        record = {}
    items = record.get("items", {})
    for name in sorted(items, key=lambda k: int(k[1:])):
        saved = items[name]
        values = saved["values"]
        require(values.keys() == original.keys() and all(valid_value(specs[k], v) for k, v in values.items()),
                "comparison_fields")
        options[name] = values
        if lengths:
            lengths[name] = saved["days"]
    # Map order is not stable in PostgreSQL JSONB. Never infer the last choice from it.
    view = dict(fields=fields, options=options, order=list(options),
                truncated=record.get("serial", 0) > len(items), recent=record.get("recent", "original"))
    for key in ("preferred", "declined"):
        if record.get(key):
            view[key] = record[key]
    if lengths:
        view["lengths"] = lengths
        if "guest_count" in fields:
            view["total_field"] = "guest_count"
            view["total_components"] = ["adults", "children_ages"]
    if current.get("recheck"):
        view["recheck"] = True
    if turn.case.focus.get("outside_chat"):
        view["outside_chat"] = True
    elif (lengths and not current.get("recheck") and record.get("priced") in options
          and record["priced"] == view["recent"]):
        view["last_priced"] = record["priced"]
    # Never carry an unanswered question across expiry or republication.
    choice = record.get("choice")
    if (choice and choice.get("revision") == current.get("recheck")
            and 0 <= int(timezone.now().timestamp()) - choice.get("at", 0) < 300):
        shown = choice["keys"]
        require(shown and len(set(shown)) == len(shown) and set(shown) <= options.keys(), "choice")
        view["pending_options"] = shown
        if choice.get("numbered"):
            view["numbered"] = True
        if choice.get("local"):
            view["local_recall"] = True
        if choice["days"] is not None:
            view["pending"] = choice["days"]
        elif len(shown) == 1 and lengths:
            view["awaiting_duration"] = True
    return view, record


def _snapshot(turn):
    """Recover dimensions only. This path cannot produce a client-visible offer."""
    from .sales_flow import closed_at, current_offer
    live = current_offer(turn.chat, turn.case, turn.state)
    if live:
        return live
    if not turn.state.offer_id or closed_at(turn.chat) or aftercare_state.frozen_draft(turn.case):
        return None
    old = Offer.objects.get(tenant=turn.tenant, case=turn.case, pk=turn.state.offer_id)
    evidence = old.evidence
    active = studio.current(turn.tenant, turn.chat.version)
    selection = evidence.get("selection", {})
    if (evidence["based_on"] + 1 != turn.state.seq
            or old.currency != active.config["profile"]["currency"]
            or evidence["source"] != "fixture"):
        return None
    # A recorded explicit selection can constrain a read-only lookup. It cannot
    # renew the selection deadline or authorize a form after republication.
    if selection is not None and not (
            isinstance(selection, dict) and selection.get("explicit") is True
            and selection.get("id") == evidence["rate_id"]
            and selection.get("version") == evidence["version"]
            and type(selection.get("at")) is int):
        return None
    dimensions = {k: v for k, v in evidence["calculation"].items() if k != "amount"}
    return dict(calculation=dimensions, rate_id=evidence["rate_id"], read_only=selection is not None,
                currency=old.currency, recheck=str(active.pk))


def attach(turn, packet):
    if not _eligible(turn) or turn.profile["adapter"] not in DIMENSIONS:
        return
    current = _snapshot(turn)
    if not current:
        return
    if turn.profile["adapter"] == "exely" and not packet.get("calendar"):
        from .periods import attach_duration
        extra = packet.copy()
        attach_duration(turn, extra)
        if not extra.get("calendar"):
            return
        packet.update(extra)
    try:
        packet["comparison"], _ = _view(turn, current, packet["fields"])
        # This enables the unsubmitted-draft dialogue, never acceptance.
        packet["draft_quote"] = True
    except (KeyError, TypeError, ValueError):
        return


def history_entry(record, name, values, days=None, rate=None):
    """Keep insertion order by immutable numeric id, independent of JSONB key order."""
    items = dict(record.get("items", {}))
    serial = record.get("serial", 0)
    if name is None:
        serial += 1
        name = "v" + str(serial)
        if len(items) >= LIMIT:
            oldest = min(items, key=lambda k: int(k[1:]))
            del items[oldest]
    if name != "original":
        items[name] = dict(values=values, days=days, rate=rate or items.get(name, {}).get("rate"))
    return dict(items=items, serial=serial, recent=name)


def _remember(turn, record, name, values, days, rate):
    if review_required(turn.case, turn.state):
        turn.case.focus["review_offer"] = str(turn.state.offer_id)
    updated = dict(anchor=_anchor(turn), **history_entry(record, name, values, days, rate))
    name = updated["recent"]
    retained = {"original", *updated["items"]}
    if record.get("preferred") in retained:
        updated["preferred"] = record["preferred"]
    declined = [k for k in record.get("declined", []) if k in retained and k != name]
    if declined:
        updated["declined"] = declined
    turn.case.focus[KEY] = updated
    return name


def review_required(case, state):
    """Keep a retired offer blocked even if its replacement is later evicted."""
    if not state.offer_id:
        return False
    focus = case.focus
    if focus.get("review_offer") == str(state.offer_id):
        return True
    # Conversations started before the new guard may already have a preference.
    saved = focus.get(KEY, {})
    return (saved.get("anchor", {}).get("offer") == str(state.offer_id)
            and (saved.get("preferred") not in (None, "original")
                 or "original" in saved.get("declined", ())))


def _priced_option(record, name):
    # An unavailable configuration can stay in the notebook for discussion.
    # It has no rate to bind to a form until the next successful calculation.
    return name == "original" or bool(record.get("items", {}).get(name, {}).get("rate"))


def _offer_review(turn, name):
    """Issue one short-lived pointer to an option, never a price or consent."""
    if (not name or turn.case.focus.get("outside_chat")
            or not _priced_option(turn.case.focus.get(KEY, {}), name)):
        return
    active = studio.current(turn.tenant, turn.chat.version)
    item = dict(id=str(uuid4()), name=name, at=int(timezone.now().timestamp()),
                version=str(active.pk), catalog=active.digest)
    turn.case.focus["review_option"] = item
    turn.extra["choice_id"] = item["id"]


def _current_choice(turn, active, now):
    """A comparison can be reopened but cannot be renewed by reconnecting."""
    saved = turn.case.focus.get("review_option")
    if (not saved or turn.actor or turn.chat.pending_input
            or turn.case.focus.get("outside_chat") or turn.unread_offer()
            or saved.get("version") != str(active.pk) or saved.get("catalog") != active.digest
            or not 0 <= int(now.timestamp()) - saved["at"] < 300):
        return None
    if saved.get("kind") == "preview":
        from .session_comparison import eligible_review
        return saved if eligible_review(turn, saved) else None
    if not _eligible(turn):
        return None
    record = turn.case.focus.get(KEY, {})
    key = saved["name"]
    if (record.get("anchor") != _anchor(turn) or key in record.get("declined", ())
            or not _priced_option(record, key)):
        return None
    return saved


def resume_choice(turn):
    """Only the guest may recover a pointer. No contact, quote or consent is issued."""
    if (turn.actor or not turn.case.focus.get("review_option")
            or getattr(turn.chat, "channel_thread", None) or aftercare_state.frozen_draft(turn.case)):
        return None
    active = studio.current(turn.tenant, turn.chat.version)
    saved = _current_choice(turn, active, timezone.now())
    if saved and saved.get("kind") != "preview":
        # The pointer may have been issued just before an explicit quote
        # expired. Reconnection must not advertise a now-blocked form.
        current = _snapshot(turn)
        if not current or current.get("read_only"):
            return None
    return saved["id"] if saved else None


def prepare(turn):
    """Resolve only server-owned data under the normal chat and case locks."""
    from ..workflow import canonical_id
    from ..core.instructions import public_field
    token = canonical_id(turn.data["choice_id"])
    active = turn.active
    saved = _current_choice(turn, active, turn.now)
    if not saved or saved["id"] != token:
        raise Conflict("option_changed")
    if saved.get("kind") == "preview":
        from .session_comparison import prepare_review
        return prepare_review(turn, saved)
    current = _snapshot(turn)
    if not current or current.get("read_only"):
        raise Conflict("recheck_required")
    context = turn.context()
    public = [f for f in context["fields"] if public_field(f, context["private"])]
    view, record = _view(turn, current, public)
    key = saved["name"]
    if (not record or key not in view["options"] or key in view.get("declined", ())
            or view.get("pending_options")):
        raise Conflict("option_changed")
    fields = dict(view["options"][key])
    rate = current["rate_id"] if key == "original" else record["items"][key].get("rate")
    if not rate:
        raise Conflict("recheck_required")
    if "lengths" in view:
        start = date.fromisoformat(turn.facts()["check_in"])
        fields["check_out"] = (start + timedelta(days=view["lengths"][key])).isoformat()
        if "guest_count" in turn.facts():
            fields["guest_count"] = _total(fields)
    # No amount from memory. The exact rate must still match the new facts
    # and be available. Any rejection rolls back the entire command.
    turn.record_fields(fields, explicit=fields)
    # A customer-picked tariff stays pinned. An adapter-selected key
    # constrains this recalculation only, just as it did in the original quote.
    turn.select_rate(rate, explicit=bool(turn.case.focus.get("pending_rate")))
    turn.quote()
    offer = turn.extra.get("offer")
    if not offer or offer["rate_id"] != rate:
        raise Conflict("recheck_required")
    identity = ("category",) if "lengths" in view else ("service", "kind", "session")
    if any(offer["calculation"][k] != current["calculation"][k] for k in identity):
        raise Conflict("option_changed")
    turn.trace["prepared_comparison"] = dict(option=key, version=str(active.pk))


def _preference(turn, record, view, query, current):
    """Only remember a conversational focus. Never modify the offered configuration."""
    key, lang = query.source, query.language
    require(key in view["options"] and not view.get("outside_chat")
            and query.preference in ("prefer", "decline") and not query.values
            and query.days is None and not query.confirmations, "invalid_preference")
    updated = dict(record, anchor=_anchor(turn))
    declined = [k for k in record.get("declined", []) if k != key]
    if query.preference == "decline":
        declined.append(key)
        if updated.get("preferred") == key:
            updated.pop("preferred")
        if view["recent"] == key:
            updated["recent"] = None
        text = {"ru": "Хорошо, отложим этот вариант.", "en": "Sure, let’s set that option aside.",
                "ky": "Макул, бул вариантты азырынча четке коёлу."}[lang]
    else:
        updated["preferred"] = key
        label = _label(view["options"][key], lang)
        nights = view.get("lengths", {}).get(key)
        if nights:
            label += {"ru": f", ночей — {nights}", "en": f", {nights} " + ("night" if nights == 1 else "nights"),
                      "ky": f", {nights} түн"}[lang]
        text = {"ru": f"Хорошо, пока ориентируемся на этот вариант ({label}).",
                "en": f"Let’s keep this option in mind — {label}.",
                "ky": f"Макул, азырынча ушул вариантты карайлы — {label}."}[lang]
    updated["declined"] = declined
    if ((query.preference == "prefer" and key != "original")
            or (query.preference == "decline" and key == "original")
            or review_required(turn.case, turn.state)):
        turn.case.focus["review_offer"] = str(turn.state.offer_id)
    turn.case.focus[KEY] = updated
    turn.message("assistant", text)
    if query.preference == "prefer" and not current.get("read_only"):
        _offer_review(turn, key)


def _total(values):
    ages = values["children_ages"]
    return values["adults"] + (0 if ages == "none" else len(ages.split(",")))


def _unresolved_duration(view, query, text):
    """A repeated total can fix the party, yet leave two or more lengths open."""
    if (not view.get("lengths") or query.days
            or (query.confirm_only and not query.require_unique_total)
            or query.confirmations or query.values.keys() != {"guest_count"}
            or view.get("outside_chat") or view.get("truncated")):
        return None
    options = view["options"]
    order = view.get("pending_options", ()) if query.answering else view["order"]
    matches = [k for k in order if k not in view.get("declined", ())
               and _total(options[k]) == query.values["guest_count"]]
    if (len({view["lengths"][k] for k in matches}) < 2
            or any(options[k] != options[matches[0]] for k in matches)
            or (query.source != "ambiguous" and query.source not in matches)):
        return None
    # A separately corroborated position can distinguish identical parties.
    # Do not infer a target from an ordinal on its own.
    from ..core.option_position import displayed_ranks
    if (not view.get("declined") and (query.answering or not view.get("pending_options"))
            and query.source in matches and displayed_ranks(text) == [order.index(query.source) + 1]):
        return None
    # Only the party is retained. The normal single-party clarification
    # accepts a verified duration, never a bare affirmation or a stale index.
    return replace(query, source=matches[0], confirm_only=True, ask_duration=True)


def _choose(view, query):
    if query.confirm_only:
        return None, None
    options = view["options"]
    changes = dict(query.values)
    total = changes.pop("guest_count", query.confirmations.get("guest_count"))
    if query.require_unique_total:
        # A disputed pause establishes only the size. A shared headcount
        # cannot identify which of two displayed groups was intended.
        shown = view.get("pending_options", ())
        if (total is None or query.source not in shown or changes or
                any(_total(options[k]) == total and options[k] != options[query.source] for k in shown)):
            return None, None
    # A surviving match by headcount alone proves neither the duration nor
    # the composition of an earlier, evicted group.
    if view.get("truncated") and total is not None and not changes and not query.answering:
        return None, None
    if query.source == "ambiguous":
        if query.answering:  # retry of an unresolved selection
            return None, None
        if view.get("truncated") or view.get("declined"):
            return None, None
        if total is None and len(options) == 1:
            return None, None
        matches = [k for k, v in options.items() if total is None or _total(v) == total]
        if (not matches or changes or (len(matches) != 1 and
                (not query.days or any(options[k] != options[matches[0]] for k in matches)))):
            return None, None
        name = matches[0]
    else:
        name = query.source
        if total is not None and not changes and not query.answering and any(
                _total(v) == total and v != options[name] for v in options.values()):
            return None, None
    values = options[name] | changes
    if total is not None and _total(values) != total:
        return None, None
    return values, query.days or view.get("lengths", {}).get(name)


def _label(values, language):
    if "participants" in values:
        count = values["participants"]
        return {"ru": f"участников — {count}", "en": f"participants — {count}",
                "ky": f"катышуучулар — {count}"}[language]
    ages = values["children_ages"]
    adults = str(values["adults"])
    if language == "ru":
        group = adults + (" взрослый" if adults == "1" else " взрослых")
        if ages == "none":
            group += " без детей"
        elif "," in ages:
            group += f", дети ({ages.replace(',', ', ')} лет)"
        else:
            unit = "год" if ages == "1" else "года" if 2 <= int(ages) <= 4 else "лет"
            group += f" и ребёнок {ages} {unit}"
        if values["rooms"] != 1:
            group += f", номеров — {values['rooms']}"
        return group
    if language == "en":
        result = adults + (" adult" if adults == "1" else " adults")
        if ages != "none":
            if "," in ages:
                result += " and children aged " + ages.replace(",", ", ")
            else:
                result += f" and a child aged {ages}"
        if values["rooms"] != 1:
            result += f", {values['rooms']} rooms"
        return result
    result = f"{adults} чоң киши"
    if ages != "none":
        result += f", балдардын жашы {ages}"
    if values["rooms"] != 1:
        result += f", бөлмө {values['rooms']}"
    return result


def _question(turn, record, view, query, revision):
    lang = query.language
    options = {k:v for k,v in view["options"].items() if k not in view.get("declined", [])}
    total = query.values.get("guest_count", query.confirmations.get("guest_count"))
    if query.local_choices:
        options = {k: options[k] for k in query.local_choices}
    elif query.confirm_only and query.source in options:
        options = {query.source: options[query.source]}
    elif query.answering and query.source == "ambiguous":
        options = {k: options[k] for k in view["pending_options"]}
    elif total is not None and (query.source == "ambiguous" or view.get("truncated")):
        matching = {k: v for k, v in options.items() if _total(v) == total}
        if matching:
            options = matching
    # Create labels and keys in one pass. A fixed duration collapses otherwise
    # identical compositions. Their hidden keys must not be choices in the API.
    labels = {}
    if query.confirm_only and query.source == "ambiguous" and len(view["fields"]) == 1:
        turn.message("assistant", {"ru": "На сколько человек проверить?",
                                   "en": "How many people should I check for?",
                                   "ky": "Канча кишиге текшерейин?"}[lang])
        return
    for key, values in options.items():
        label = _label(values, lang)
        if not query.days and key in view.get("lengths", {}):
            unit = {"ru": "ночей", "en": "nights", "ky": "түн"}[lang]
            label += f" ({unit} — {view['lengths'][key]})"
        labels.setdefault(label, key)
    days = query.days
    if query.ask_duration:
        require(len(labels) == 1 and query.source in options and not days, "duration")
    if (query.ask_duration or (len(options) == 1 and not days and view.get("lengths")
                               and (view.get("awaiting_duration") or
                                    (view.get("truncated") and total is not None and not query.confirm_only)))):
        group = _label(next(iter(options.values())), lang)
        text = {"ru": f"На сколько ночей посчитать этот вариант ({group})?",
                "en": f"How many nights should I use for this option ({group})?",
                "ky": f"Бул вариантты ({group}) канча түнгө эсептейин?"}[lang]
    elif len(labels) == 1 and (query.confirm_only or query.days or view.get("declined")):
        key = next(iter(labels.values()))
        group = _label(options[key], lang)
        days = days or view.get("lengths", {}).get(key)
        if days:
            group += {"ru": f", ночей — {days}", "en": f" for {days} " + ("night" if days == 1 else "nights"),
                      "ky": f", {days} түн"}[lang]
        text = {"ru": f"Вы имеете в виду этот вариант — {group}?",
                "en": f"Did you mean {group}?",
                "ky": f"Ушул вариантты айтып жатасызбы — {group}?"}[lang]
    elif len(labels) < 2:
        labels.clear()
        text = {"ru": "Какие параметры взять для сравнения?", "en": "Which details should I compare?",
                "ky": "Салыштыруу үчүн кайсы маалыматтарды колдоноюн?"}[lang]
    else:
        joiner = {"ru": " или ", "en": " or ", "ky": " же "}[lang]
        if all(set(v) == {"participants"} for v in options.values()):
            counts = joiner.join(str(options[k]["participants"]) for k in labels.values())
            text = {"ru": f"Сколько вас будет на занятии — {counts}?",
                    "en": f"How many people will be joining the class, {counts}?",
                    "ky": f"Сабакка канча киши келет — {counts}?"}[lang]
        else:
            prefix = {"ru": "Какой вариант посчитать", "en": "Which option should I price",
                      "ky": "Кайсы вариантты эсептейин"}[lang]
            text = f"{prefix} — {joiner.join(labels)}?"
    keys = list(labels.values())
    previous = record.get("choice", {})
    retry = bool(keys and view.get("pending_options") == keys and previous.get("days") == days)
    if retry and len(keys) > 1:
        if previous.get("retried"):
            text = {"ru": "Можно просто описать нужный вариант своими словами.",
                    "en": "You can describe the option in your own words.",
                    "ky": "Каалаган вариантыңызды өз сөзүңүз менен жазсаңыз болот."}[lang]
        else:
            lines = [f"{i}. {label}" for i, label in enumerate(labels, 1)]
            prompt = {"ru": "Какой из вариантов вам нужен? Можно ответить номером.",
                      "en": "Which option did you mean? You can reply with its number.",
                      "ky": "Кайсы вариантты каалайсыз? Номерин жазсаңыз болот."}[lang]
            text = "\n".join([prompt, *lines])
    turn.message("assistant", text)
    if labels:
        # Restating the same choice must not renew its eligibility window.
        choice = (dict(previous, retried=True, numbered=len(keys) > 1 and not previous.get("retried")) if retry else
                  dict(keys=keys, days=days, revision=revision, at=int(timezone.now().timestamp()),
                       local=bool(query.local_choices)))
        turn.case.focus[KEY] = dict(record, anchor=_anchor(turn), choice=choice)


class _SourceUnavailable(Exception):
    pass


def _calculate(turn, current, values, days, remembered_rate, language):
    facts = turn.facts() | values
    if days is not None:
        require(type(days) is int and 1 <= days <= 100, "duration")
        facts.pop("guest_count", None)
        facts["category"] = current["calculation"]["category"]
        start = date.fromisoformat(facts["check_in"])
        facts["check_out"] = (start + timedelta(days=days)).isoformat()
    active = studio.current(turn.tenant, turn.chat.version)
    config = studio.live_config(turn.chat.version, active)
    sales.quote_stage(config["profile"], facts)
    rates, reason = sales.options(config, facts, sales.confirmed(active, turn.customer, turn.chat),
                             timezone.localdate(timezone.now()).isoformat())
    if reason in ("source_unavailable", "campaign_conflict"):
        raise _SourceUnavailable
    key = current["rate_id"]
    if current.get("recheck"):
        key = remembered_rate
        if key not in rates:
            return None
    if key not in rates:
        if len(rates) != 1 or all(turn.facts().get(k) == v for k, v in values.items()):
            return None
        key, = rates
    item = rates[key]
    calc = sales.basis(config, key, facts)
    if current.get("recheck") and current["calculation"]["unit"] == "participant":
        require(all(calc[k] == current["calculation"][k] for k in ("service", "session", "kind")),
                "different_activity")
    if Decimal(calc["amount"]) * calc["quantity"] != Decimal(item["total"]):
        raise Conflict("calculation_mismatch")
    turn.trace["comparison"] = dict(source="fixture", version=str(active.pk), rate=key,
                                    total=item["total"], calculation=calc)
    # Apply published copy only to this presentation. Offer evidence remains canonical.
    copy = config["catalog"][key].get("translations", {}).get(language)
    if copy:
        terms = copy["terms"]
        if "package_terms" in copy:
            terms += " " + copy["package_terms"][str(calc["nights"])]
        item = dict(item, label=copy["label"], terms=terms)
    return calc, item, key


def _answer(result, values, current, lang, *, repeat=False, local=False):
    label = _label(values, lang)
    if not result:
        if "participants" in values:
            count = values["participants"]
            if current["calculation"]["kind"] == "membership":
                return {"ru": f"Пока не могу подтвердить условия абонемента для всей группы ({count} чел.).",
                        "en": f"I can’t confirm membership terms for a group of {count} right now.",
                        "ky": f"Азыр {count} кишиге абонементтин шарттарын ырастай албайм."}[lang]
            return {"ru": f"Пока не могу подтвердить места для всей группы ({count} чел.) на этом занятии.",
                    "en": f"I can’t confirm enough places for a group of {count} in this class.",
                    "ky": f"Бул сабакка {count} кишиге орун бар экенин азыр ырастай албайм."}[lang]
        return {"ru": f"Для варианта «{label}» пока не могу подтвердить цену по доступным тарифам.",
                "en": f"I can’t confirm a rate for this option ({label}).",
                "ky": f"Бул варианттын ({label}) баасын азыр тактай албайм."}[lang]
    calc, item, _ = result
    cost = amount(item["total"], current["currency"])
    if calc["unit"] != "participant":
        start, end = (date.fromisoformat(calc[k]) for k in ("check_in", "check_out"))
        label = f"{start:%d.%m.%Y}–{end:%d.%m.%Y}, {label}"
    terms = ""
    if item["terms"] != current.get("terms"):
        detail = item["terms"].rstrip(".")
        if calc["quantity"] > 1:
            detail += " — " + amount(calc["amount"], current["currency"])
        terms = " " + detail + "."
    title = item["label"].removeprefix("Демо · ")
    demo = {"en":"Demo", "ru":"Демо", "ky":"Демо"}[lang]
    if current.get("recheck"):
        lead = {"ru": "Общая стоимость сейчас", "en": "Current total", "ky": "Азыр жалпы"}[lang]
        return f"{demo} · {title}, {label}. {lead} — {cost}.{terms}"
    if local and calc["unit"] != "package":
        return f"{demo} · {cost}."
    total = {"ru": "Итого", "en": "Total", "ky": "Жалпы"}[lang]
    old = current["calculation"]
    same_stay = (calc["unit"] in ("night", "package") and old["unit"] == calc["unit"]
                 and "total" in current
                 and all(calc[key] == old[key] for key in ("check_in", "rooms", "category")))
    different_group = same_stay and any(calc[k] != old[k] for k in ("adults", "children_ages"))
    duration_only = (same_stay and result[2] == current["rate_id"] and not different_group
                     and calc["check_out"] != old["check_out"])
    if duration_only or (different_group and calc["unit"] == "night"):
        # Only a currently verified quote can supply the baseline. The recheck
        # branch above must never show an expired amount or compute a delta.
        prior = amount(current["total"], current["currency"])
        old_end = date.fromisoformat(old["check_out"]).strftime("%d.%m.%Y")
        delta = Decimal(item["total"]) - Decimal(current["total"])
        change = amount(abs(delta), current["currency"])
        previous = {"ru": f"При выезде {old_end} — {prior}.",
                    "en": f"Checking out on {old_end} would cost {prior}.",
                    "ky": f"{old_end} күнү чыксаңыз, жалпы баасы {prior}."}[lang]
        if different_group:
            group = _label(old, lang)
            previous = {"ru": f"Исходный вариант ({group}, выезд {old_end}) — {prior}.",
                        "en": f"Original option ({group}, check-out {old_end}) — {prior}.",
                        "ky": f"Баштапкы вариант ({group}, чыгуу {old_end}) — {prior}."}[lang]
        if delta:
            word = ({"ru": "дороже", "en": "more", "ky": "кымбат"} if delta > 0 else
                    {"ru": "дешевле", "en": "less", "ky": "арзан"})[lang]
            if repeat:
                difference = {"ru": f"На {change} {word}", "en": f"{change} {word}",
                              "ky": f"{change} {word}"}[lang]
                return f"{demo} · {difference}. {title}, {label} — {cost}. {previous}{terms}"
            total_line = {"ru": f"{cost} — на {change} {word}.",
                          "en": f"{cost}, which is {change} {word}.",
                          "ky": f"{cost}, айырмасы {change} {word}."}[lang]
        else:
            same = {"ru": "Стоимость та же", "en": "Same total", "ky": "Баасы бирдей"}[lang]
            total_line = f"{cost}. {same}."
        return f"{demo} · {title}, {label}. {total} {total_line}{terms} {previous}"
    return f"{demo} · {title}, {label}. {total} {cost}.{terms}"


def respond(turn, query):
    """Check the live offer and model-visible alternatives again after the network round trip."""
    from ..core.price_dialogue import REPLIES
    current = _snapshot(turn) if _eligible(turn) else None
    if current:
        try:
            context = turn.context()
            from ..core.instructions import public_field
            public = [f for f in context["fields"] if public_field(f, context["private"])]
            view, record = _view(turn, current, public)
            require(query.context == digest(view), "stale_comparison")
            if query.preference:
                _preference(turn, record, view, query, current)
                return
            if current.get("recheck"):
                turn.trace["comparison_recheck"] = current["recheck"]
                if (view.get("lengths") and not view.get("outside_chat")
                        and date.fromisoformat(turn.facts()["check_in"]) < timezone.localdate()):
                    turn.message("assistant", {
                        "ru": "Прежняя дата заезда уже прошла. Когда планируете заехать и выехать?",
                        "en": "The previous check-in date has passed. What are your new check-in and check-out dates?",
                        "ky": "Мурунку келүү күнү өтүп кетти. Эми кайсы күнү келип, кайсы күнү кетесиз?",
                    }[query.language])
                    return
            if unresolved := _unresolved_duration(view, query, turn.data.get("text", "")):
                _question(turn, record, view, unresolved, current.get("recheck"))
                return
            values, days = _choose(view, query)
            if values is None:
                if view.get("outside_chat"):
                    if query.local_choices:
                        # Only the verified duration enters the question, never a guessed group.
                        turn.case.focus.pop("outside_chat", None)
                        _question(turn, record, view, query, current.get("recheck"))
                        return
                    # A disputed or evicted index is never a pending candidate.
                    # A bare yes must not resolve it or resume the previous topic.
                    turn.message("assistant", {
                        "ru": "Какой вариант из этого чата вы имеете в виду? Напомните его условия.",
                        "ky": "Ушул чаттагы кайсы вариантты айтып жатасыз? Шарттарын эске сала кетесизби?",
                        "en": "Which estimate here did you mean? Please remind me of the details.",
                    }[query.language])
                    return
                _question(turn, record, view, query, current.get("recheck"))
                return
            if sales.unsupported_rooms(turn.state.adapter, values):
                # Keep the base quote, but don't advertise it as a review
                # of the unsupported alternative, including after reconnect.
                turn.case.focus["unpriced_alternative"] = True
                turn.extra["reason"] = "unsupported_room_count"
                turn.message("assistant", hotel_voice.room_limit(query.language))
                return
            name = next((k for k, v in view["options"].items()
                         if v == values and view.get("lengths", {}).get(k) == days), None)
            if name in view.get("declined", []) and query.source != name:
                _question(turn, record, view, query, current.get("recheck"))
                return
            # A different duration may keep the same composition. Re-use
            # only its tariff key, never its amount or eligibility.
            base = name
            if base is None and values == view["options"].get(query.source):
                base = query.source
            rate = (current["rate_id"] if base == "original" else
                    record.get("items", {}).get(base, {}).get("rate"))
            # Changing headcount alone cannot change the activity. The original
            # key is a lookup constraint, never proof of availability or cost.
            if not rate and current["calculation"]["unit"] == "participant":
                rate = current["rate_id"]
            if current.get("recheck") and not rate:
                turn.message("assistant", REPLIES["expired"][query.language])
                return
            result = _calculate(turn, current, values, days, rate, query.language)
            if current.get("recheck") or timezone.now() < current["expires_at"]:
                # Lead with the difference only for a repeat of the last variation.
                repeat = bool(result and name and name != "original" and name == view.get("recent")
                              and query.source == name and not query.values and not query.days
                              and not query.answering and not query.confirmations and not view.get("outside_chat")
                              and rate == result[2] and not current.get("recheck"))
                if result or not current.get("recheck") or current["calculation"]["unit"] == "participant":
                    name = _remember(turn, record, name, values, days, result and result[2])
                turn.case.focus.pop("outside_chat", None)
                local = (view.get("outside_chat") or (view.get("local_recall") and query.answering
                         and not query.values and name == query.source and days == view.get("pending")))
                turn.message("assistant", _answer(result, values, current, query.language, repeat=repeat,
                                                  local=bool(local and result and rate == result[2])))
                if result:
                    if not local and not current.get("recheck"):
                        turn.case.focus[KEY]["priced"] = name
                    if not current.get("read_only"):
                        _offer_review(turn, name)
                return
        except _SourceUnavailable:
            turn.message("assistant", {
                "ru": "Сейчас не удаётся проверить цену и наличие. Попробуйте чуть позже.",
                "en": "I can’t check the price and availability right now. Please try again later.",
                "ky": "Азыр бааны жана бош орундарды текшере албай жатам. Бир аздан кийин кайра аракет кылыңыз.",
            }[query.language])
            return
        except (ValueError, KeyError, OverflowError, TypeError, Conflict):
            pass
    turn.message("assistant", REPLIES["expired"][query.language])

