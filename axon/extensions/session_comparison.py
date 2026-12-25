"""Case-local group sizes and separately expiring previews before a session is selected."""
from uuid import uuid4

from django.utils import timezone

from architecture.profiles.validator import valid_value
from .. import aftercare_state, studio
from ..core.common import Conflict, digest
from ..core.instructions import public_field
from ..core.questions import review_fields
from ..core.reply_style import amount
from . import comparisons, sales

KEY = "session_preview"


def remember(turn, row):
    slot, rate, _ = row
    turn.case.focus[KEY] = dict(turn.focus_item("participants"), rate=rate, slot=slot,
                                epoch=turn.chat.epoch, version=str(turn.active.pk), case=str(turn.case.pk),
                                original=turn.facts()["participants"])


def review_hint(lang):
    return {
        "ru": " Можно перейти к заявке и проверить детали перед отправкой.",
        "en": " You can review the details on the form before sending your request.",
        "ky": " Өтүнмөнү жөнөтүүдөн мурун маалыматтарды текшерип алсаңыз болот.",
    }[lang]


def offer_review(turn):
    """Attach a form action to a verified, unique preview. Never infer consent from speech."""
    item = turn.case.focus.get(KEY)
    preview = turn.trace.get("preview", {})
    # A reply can be minutes newer than the input that prompted it. The
    # preview itself is anchored to issuance time, not to the incoming turn.
    if (not item or turn.reply_event
            or preview.get("rates") != [item["rate"]] or preview.get("version") != item["version"]
            or item.get("last_unpriced") or not _fresh(item, turn.now)):
        return
    count = preview.get("quantity", item["original"])
    if not preview.get("total") and item["event"] != turn.event_id:
        return
    active = studio.current(turn.tenant, turn.chat.version)
    patch = {"participants": count, "session_id": item["slot"]}
    if str(active.pk) != item["version"] or _requires_review(turn, active, patch):
        return
    saved = dict(id=str(uuid4()), kind="preview", count=count, at=item.get("priced_at", item["at"]),
                 version=item["version"], catalog=active.digest,
                 event=item["event"])
    if eligible_review(turn, saved):
        turn.case.focus["review_option"] = saved
        turn.extra["choice_id"] = saved["id"]


def interrupt(turn):
    """Preserve discussed groups, but never assume an unread change left the group intact."""
    item = turn.case.focus.get(KEY)
    if item and turn.case.stage == "intake" and not turn.state.offer_id:
        item["last_unpriced"] = True


def needs_quantity(turn):
    """A session-only form may predate a different or unresolved group."""
    item = turn.case.focus.get(KEY)
    if not item or turn.case.stage != "intake" or turn.state.offer_id:
        return False
    return (bool(turn.case.focus.get("outside_chat"))
            or _history(item).get("recent", "original") != "original"
            or any(item.get(k) for k in ("last_unpriced", "asking", "unresolved")))


def _fresh(item, now):
    return 0 <= int(now.timestamp()) - item.get("priced_at", item["at"]) < 300


def _requires_review(turn, active, patch):
    return any(review_fields(version.config.get("assistant", {}), turn.facts(), patch)
               for version in (turn.chat.version, active))


def _in_scope(turn, item):
    return (item and turn.state.adapter == "sport" and turn.case.stage == "intake"
            and not turn.state.offer_id and turn.chat.mode == "auto" and not turn.actor
            and not turn.external_channel and not turn.origin and not turn.reply_event and not turn.simulator
            and turn.needed() == ["session_id"] and not {"session_id", "participants"} & turn.hidden
            and item.get("case", str(turn.case.pk)) == str(turn.case.pk)
            and item["epoch"] == turn.chat.epoch and item["revision"] == turn.state.seq
            and item["source"] == turn.source_key() and item["original"] == turn.facts().get("participants")
            and not any(turn.case.focus.get(k) for k in ("recheck", "required_choice", "pending_rate"))
            and not aftercare_state.frozen_draft(turn.case))


def eligible_review(turn, saved):
    item = turn.case.focus.get(KEY)
    if (not _in_scope(turn, item) or turn.case.focus.get("outside_chat")
            or item.get("asking") or item.get("unresolved") or item.get("last_unpriced")
            or item["version"] != saved["version"]
            or item.get("priced_at", item["at"]) != saved["at"] or item["event"] != saved["event"]):
        return False
    history = _history(item)
    name = history.get("recent", "original")
    count = (item["original"] if name == "original"
             else history.get("items", {}).get(name, {}).get("values", {}).get("participants"))
    return type(count) is int and count == saved["count"]


def prepare_review(turn, saved):
    """Recheck the exact slot, quantity and tariff before creating a new draft."""
    item = turn.case.focus[KEY]
    patch = {"participants": saved["count"], "session_id": item["slot"]}
    if _requires_review(turn, turn.active, patch):
        raise Conflict("profile_review")
    config = studio.live_config(turn.chat.version, turn.active)
    rows = sales.session_preview(config, turn.facts() | {"participants": saved["count"]},
                                 timezone.localdate(turn.now).isoformat())
    if len(rows) != 1 or rows[0][:2] != (item["slot"], item["rate"]):
        raise Conflict("recheck_required")
    turn.record_fields(patch, explicit=patch)
    turn.select_rate(item["rate"], explicit=False)
    turn.quote()
    offer = turn.extra.get("offer")
    if (not offer or offer["rate_id"] != item["rate"] or offer["total"] != rows[0][2]["total"]
            or offer["calculation"]["session"] != item["slot"]
            or offer["calculation"]["quantity"] != saved["count"]):
        raise Conflict("recheck_required")
    turn.trace["prepared_comparison"] = dict(option="preview", version=saved["version"])


def _history(item):
    # 0.64 could overwrite v1. Its original position is then unknown.
    if "latest" in item:
        return dict(items={"v1": {"values": {"participants": item["latest"]}}},
                    serial=1, recent=item.get("recent", "v1"))
    return item


def view(turn):
    item = turn.case.focus.get(KEY)
    now = turn.reply_at or turn.now
    if (not _in_scope(turn, item)
            or not item["at"] <= item.get("priced_at", item["at"]) <= int(now.timestamp())):
        return None
    active = studio.current(turn.tenant, turn.chat.version)
    profile = active.config["profile"]
    rate = active.config["catalog"].get(item["rate"])
    facts = turn.facts()
    if (profile["currency"] != turn.profile["currency"] or not rate
            or rate["service"] != facts.get("service") or rate["kind"] != facts.get("kind")
            or rate["session_id"] != item["slot"]):
        return None
    current = {s["id"]: s for s in profile["fields"] if public_field(s, profile.get("private", ()))}
    if not {"participants", "session_id"} <= current.keys():
        return None
    if active.pk != turn.chat.version_id:
        try:
            studio.live_config(turn.chat.version, active)
            sales.quote_stage(profile, facts | {"session_id": item["slot"]})
        except (Conflict, ValueError):
            return None
    options = {"original": {"participants": item["original"]}}
    history = _history(item)
    items = history.get("items", {})
    for name in sorted(items, key=lambda k: int(k[1:])):
        options[name] = {"participants": items[name]["values"]["participants"]}
    if not all(valid_value(spec, value["participants"]) for value in options.values()
               for spec in (current["participants"], turn.state.specs["participants"])):
        return None
    awaiting = (item.get("asking") or item.get("unresolved")) and (
        item.get("asked_version", turn.chat.version.number) == active.number
        and 0 <= int(now.timestamp()) - item.get("asked_at", item["at"]) < 900)
    result = dict(fields=["participants"], options=options, order=list(options),
                  recent=history.get("recent", "original"),
                  truncated=bool(item.get("truncated")) or history.get("serial", 0) > len(items),
                  last_unpriced=bool(item.get("last_unpriced")),
                  price_preview=True, awaiting_quantity=bool(awaiting), _preview_version=active.number)
    if turn.case.focus.get("outside_chat"):
        result.update(outside_chat=True, awaiting_quantity=False)
    if str(active.pk) != item["version"] or not _fresh(item, now):
        result["recheck"] = True
    return result


def ask_quantity(turn, lang):
    if turn.case.focus.get("outside_chat"):
        turn.message("assistant", {
            "ru": "Какой вариант из этого чата вы имеете в виду?",
            "en": "Which option from this chat did you mean?",
            "ky": "Ушул чаттагы кайсы вариантты айтып жатасыз?",
        }[lang])
        return
    if context := view(turn):
        if context["awaiting_quantity"] and turn.case.focus[KEY].get("asking"):
            turn.case.focus[KEY].pop("asking")
            turn.case.focus[KEY]["unresolved"] = True
            turn.message("assistant", {"ru": "Когда определитесь, пришлите только число участников. Я посчитаю стоимость.",
                                       "en": "When you’re ready, send just the group size and I’ll check the price.",
                                       "ky": "Чечкенде, катышуучулардын санын гана жазыңыз. Баасын эсептеп берем."}[lang])
            return
        turn.case.focus[KEY].update(asking=True, asked_at=int(turn.now.timestamp()),
                                    asked_version=context["_preview_version"])
    turn.message("assistant", {"ru": "На сколько человек посчитать стоимость?",
                               "en": "How many people should I price this for?",
                               "ky": "Канча кишиге эсептеп берейин?"}[lang])


def answer_pending(turn, proposal):
    """A reply to a comparison question cannot become an edit of the original."""
    item = turn.case.focus.get(KEY, {})
    if (not (item.get("asking") or item.get("unresolved")) or proposal.intent != "update"
            or set(proposal.patch) != {"participants"}):
        return False
    # After the final invitation a standalone quantity (including words)
    # is still a late answer. A separate edit must pass profile review.
    if not item.get("asking") and not proposal.price_inquiry:
        span = proposal.spans.get("participants")
        text = turn.data["text"]
        if span and any(c.isalnum() for c in text[:span[0]] + text[span[1]:]):
            return False
    context = view(turn)
    if not context or not context["awaiting_quantity"] or type(proposal.patch["participants"]) is not int:
        ask_quantity(turn, turn.reply_language)
        return True
    from ..core.alternatives import Query
    respond(turn, Query("original", proposal.patch, None, turn.reply_language, digest(context)))
    return True


def respond(turn, query):
    """Allow a comparison only. Never mutate the requested group or select a slot."""
    context = view(turn)
    lang = query.language
    if not context or query.context != digest(context):
        turn.message("assistant", {"ru": "Условия изменились. Повторить проверку?",
                                   "en": "The terms changed. Would you like me to check again?",
                                   "ky": "Шарттар өзгөрдү. Кайра текшерейинби?"}[lang])
        return
    local = bool(context.get("outside_chat"))
    if (query.source not in context["options"]
            or query.preference or query.days is not None or query.confirm_only
            or (local and (query.values or query.answering or query.confirmations
                           or query.ask_duration or query.local_choices or query.require_unique_total))
            or query.values.keys() - {"participants"}):
        ask_quantity(turn, lang)
        return
    if local:
        # Only a verified reference to an existing option can leave privacy mode.
        # It cannot introduce new values or bind an earlier quantity question.
        turn.case.focus.pop("outside_chat", None)
    item = turn.case.focus[KEY]
    count = query.values.get("participants", context["options"][query.source]["participants"])
    item.pop("unresolved", None)
    rows = []
    anchor_valid = False
    try:
        active = studio.current(turn.tenant, turn.chat.version)
        if active.number == context["_preview_version"]:
            config = studio.live_config(turn.chat.version, active)
            sales.quote_stage(active.config["profile"], turn.facts() | {
                "participants": count, "session_id": item["slot"]})
            rows = sales.session_preview(config, turn.facts() | {"participants": count},
                                         timezone.localdate(timezone.now()).isoformat())
            if not any((s, k) == (item["slot"], item["rate"]) for s, k, _ in rows):
                original = sales.session_preview(config, turn.facts(),
                                                 timezone.localdate(timezone.now()).isoformat())
                anchor_valid = any((s, k) == (item["slot"], item["rate"]) for s, k, _ in original)
    except (ValueError, Conflict):
        rows = []
    row = rows[0][2] if len(rows) == 1 and rows[0][:2] == (item["slot"], item["rate"]) else None
    if not row:
        # An unavailable source invalidates the price, not the discussion.
        item.pop("asking", None)
        item["last_unpriced"] = True
        if anchor_valid:
            # A missing quote alone does not establish a shortage. The original
            # group just verified this source, session and rate on this revision.
            matches = [key for key, rate in config["catalog"].items()
                       if rate["kind"] == "class" and rate["service"] == turn.facts()["service"]
                       and rate["session_id"] == item["slot"]]
            stock = config["catalog"][item["rate"]]["stock"]
            if matches == [item["rate"]] and stock < count:
                turn.trace["preview"] = dict(version=str(active.pk), source="fixture", rates=matches,
                                             at=turn.now.isoformat(), quantity=count, stock=stock)
                turn.message("assistant", {
                    "ru": f"Демо · На этом занятии мест для группы из {count} человек не хватит. Свободных мест — {stock}.",
                    "en": f"Demo · This class has room for {stock} people, so a group of {count} won’t fit.",
                    "ky": f"Демо · Бул сабакта {stock} бош орун бар. {count} кишиге орун жетпейт.",
                }[lang])
                return
        turn.message("assistant", {"ru": "Пока не могу подтвердить места и стоимость занятия для всей группы.",
                                   "en": "I can’t confirm availability or a price for the whole group right now.",
                                   "ky": "Азыр бүт топко орун бар экенин жана сабактын баасын ырастай албайм."}[lang])
        return
    total = amount(row["total"], turn.profile["currency"])
    turn.trace["preview"] = dict(version=str(active.pk), source="fixture", rates=[item["rate"]],
                                  at=turn.now.isoformat(), quantity=count, total=row["total"])
    # Only a newly verified price can start another review window. A read,
    # reconnect or repeat during that window cannot extend it.
    if str(active.pk) != item["version"] or not _fresh(item, turn.now):
        item.update(priced_at=int(turn.now.timestamp()), event=turn.event_id, version=str(active.pk))
        turn.trace["comparison_recheck"] = str(active.pk)
    values = {"participants": count}
    name = next((k for k, v in context["options"].items() if v == values), None)
    if not local and name and name == context["recent"] and not item.get("last_unpriced"):
        turn.trace["repeated_preview"] = lang
    item.update(comparisons.history_entry(_history(item), name, values))
    item.pop("latest", None)
    item.pop("last_unpriced", None)
    item.pop("asking", None)
    group = "одного человека" if count == 1 else f"группы из {count} человек"
    if local:
        turn.message("assistant", {
            "ru": f"Демо · По варианту из этого чата есть места для {group}. Стоимость занятия — {total}.",
            "en": f"Demo · For the option in this chat, there’s room for {count}. The total is {total}.",
            "ky": f"Демо · Ушул чаттагы вариант боюнча {count} кишиге орун бар. Сабактын жалпы баасы {total}.",
        }[lang])
        return
    turn.message("assistant", {
        "ru": f"Демо · Для {group} места есть. Стоимость занятия — {total}.",
        "en": f"Demo · There’s room for {count}. The total is {total}.",
        "ky": f"Демо · {count} кишиге орун бар. Сабактын жалпы баасы {total}.",
    }[lang])
