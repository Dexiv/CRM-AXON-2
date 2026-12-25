"""Bounded date context in an individual draft. No permission or price from a calendar label."""
from datetime import date, timedelta

from django.utils import timezone
from architecture.profiles.validator import valid_value

from .. import studio
from ..core.relative import interval


def day(turn):
    return timezone.localdate(turn.inbound_at or turn.reply_at or turn.now)


def package(turn):
    item=turn.recent("arrival_option")
    if not item or turn.reply_event or not turn.question_delivered(item["event"]):
        return None
    active=studio.current(turn.tenant,turn.chat.version)
    now=timezone.localdate(turn.now).isoformat()
    if active.pk!=turn.chat.version_id or item["epoch"]!=turn.chat.epoch:
        return None
    for r in (active.config.get("policy") or {}).get("campaigns",()):
        if (r["id"]==item["key"] and r["enabled"] and r["entitlement"] is None
                and r["stay"]=="arrive" and r["mode"]=="exclusive"
                and r["sales_from"]<=now<r["sales_until"] and now<=r["from"]):
            return {k:r[k] for k in ("from","nights")}


def current_window(turn, *, now=None):
    """Keep the original question and expiry across unrelated field updates."""
    previous = turn.case.focus.get("date_window")
    if (not previous or turn.case.stage != "intake" or turn.state.offer_id
            or turn.reply_event or turn.case.focus.get("recheck")
            or turn.case.focus.get("required_choice")
            or previous["version"] != str(turn.chat.version_id)
            or previous["epoch"] != turn.chat.epoch or previous["source"] != turn.source_key()
            or previous["window"][1] < day(turn).isoformat()
            or not 0 <= (now or turn.now).timestamp() - previous["at"] < 86400
            or not turn.question_delivered(previous["event"])):
        return None
    return previous


def attach_duration(turn, packet):
    """Expose the two existing boundaries only, never a pending window or campaign."""
    settings = turn.chat.version.config.get("assistant", {}).get("calendar")
    if not settings or turn.case.stage != "offered" or turn.reply_event or turn.external_channel:
        return
    pair = {settings["start"], settings["end"]}
    dates = {f["id"] for f in packet["fields"] if f["type"] == "date"}
    if pair <= dates and pair <= packet["facts"].keys():
        packet["today"] = day(turn).isoformat()
        packet["calendar"] = dict(start=settings["start"], end=settings["end"], events={})
        if turn.state.adapter == "exely":
            _party_reference(packet)


def _party_reference(packet):
    """A complete public party can corroborate a repeated total, never populate a field."""
    specs = {s["id"]: s for s in packet["fields"] if not s.get("private")}
    facts = packet["facts"]
    if not {"adults", "children_ages", "guest_count"} <= specs.keys():
        return
    if not all(k in facts and valid_value(specs[k], facts[k]) for k in ("adults", "children_ages")):
        return
    ages = facts["children_ages"]
    total = facts["adults"] + (0 if ages == "none" else len(ages.split(",")))
    if valid_value(specs["guest_count"], total) and "guest_count" not in facts:
        packet["preview_counts"] = {"guest_count": total}


def attach(turn, packet):
    config=turn.chat.version.config
    settings=config.get("assistant",{}).get("calendar")
    if not settings or turn.case.stage!="intake":
        return
    public={f["id"] for f in packet["fields"] if f["type"]=="date"}
    if not {settings["start"],settings["end"]} <= public:
        return
    today=day(turn).isoformat()
    packet["today"]=today
    events={r["id"]:settings["events"][r["id"]] for r in (config.get("policy") or {}).get("campaigns",())
            if r["id"] in settings["events"] and r["enabled"] and r["entitlement"] is None
            and r["sales_from"]<=today<r["sales_until"] and today<r["until"]
            and (r["stay"]=="within" or today<=r["from"])}
    if events and studio.current(turn.tenant,turn.chat.version).pk!=turn.chat.version_id:
        events={}
    cfg=dict(start=settings["start"],end=settings["end"],events=events)
    offer=package(turn)
    if offer and not public.intersection(packet["facts"]):
        cfg["package"]=offer
    previous=current_window(turn)
    if previous and not public.intersection(packet["facts"]):
        cfg["window"]=previous["window"]
        begin,finish=map(date.fromisoformat,cfg["window"])
        days=[(begin+timedelta(days=i)).isoweekday() for i in range((finish-begin).days+1)]
        cfg["weekday_choices"]=days
    packet["calendar"]=cfg


def display(day):
    return day.strftime("%d.%m.%Y")


def interrupted_question(turn, patch, facts):
    """A delivered prompt may affect wording only. Never restore its binding."""
    item = turn.case.focus.get("question")
    cfg = turn.chat.version.config.get("assistant", {}).get("calendar")
    if (not cfg or not item or item.get("clarification") or turn.reply_event
            or item["revision"] != turn.state.seq or not turn.trace.get("calendar")
            or turn.case.focus.get("recheck") or turn.case.focus.get("required_choice")
            or turn.case.focus.get("pending_rate") or turn.state.offer_id
            or item["source"] != turn.source_key() or not turn.question_delivered(item["event"])
            or not 0 <= turn.now.timestamp()-item["at"] < 86400):
        return None
    start, end = cfg["start"], cfg["end"]
    expressions=turn.trace.get("calendar",{}).get("expressions",{})
    if (not expressions.get(start,"").startswith(("@P","@W"))
            or not expressions.get(end,"").startswith("@N")
            or item["key"] in turn.hidden or item["key"] in turn.facts()):
        return None
    if not all(patch.get(k) and facts.get(k)==patch[k] for k in (start,end)):
        return None
    return item["key"],display(date.fromisoformat(facts[start])),display(date.fromisoformat(facts[end]))


def event_prompt(chat, current, rule_id, today):
    """Render public dates only from the pinned, still active campaign."""
    titles = chat.version.config["assistant"]["calendar"]["events"]
    rule = next((r for r in (current.config.get("policy") or {}).get("campaigns", ())
                 if current.pk == chat.version_id and r["id"] == rule_id and r["enabled"]
                 and r["entitlement"] is None and r["sales_from"] <= today < r["sales_until"]
                 and today < r["until"] and (r["stay"] == "within" or today <= r["from"])), None)
    if not rule or rule_id not in titles:
        return "Сейчас не могу подтвердить условия этой акции. Какие даты вас интересуют?", None
    first, last = date.fromisoformat(rule["from"]), date.fromisoformat(rule["until"])
    title = titles[rule_id]
    arrival = None
    if rule["stay"] == "arrive":
        if rule["mode"] == "exclusive":
            arrival = rule_id
        nights = sorted(rule["nights"])
        options = ", ".join(map(str, nights))
        if len(nights) > 1:
            options = ", ".join(map(str, nights[:-1])) + " или " + str(nights[-1])
        body = (f'«{title}» — заезд {display(first)}. Варианты по числу ночей — {options}. '
                'Какой вариант вам подходит?')
    elif rule["stay"] == "exact":
        body = f'«{title}» — заезд {display(first)}, выезд {display(last)}. Подойдут эти даты?'
    else:
        body = (f'«{title}» — заезд с {display(first)}, выезд не позднее {display(last)}. '
                'На какие даты проверить условия?')
    return body, arrival


def event_delivery_allowed(chat, rule_id, body):
    current = studio.current(chat.tenant, chat.version)
    expected, _ = event_prompt(chat, current, rule_id, timezone.localdate().isoformat())
    return body == expected


def respond(turn,proposal):
    """A window is an invitation to narrow the request, never an implicit update to dates."""
    cfg=turn.chat.version.config["assistant"]["calendar"]
    start,end=cfg["start"],cfg["end"]
    token=proposal.period[start]
    turn.case.focus.pop("arrival_option",None)
    turn.case.focus.pop("date_window",None)
    turn.trace["calendar"]=dict(anchor=day(turn).isoformat(),expressions=proposal.period)
    current=studio.current(turn.tenant,turn.chat.version)
    window=arrival=None
    if token.startswith("@event."):
        body, arrival = event_prompt(turn.chat, current, token[7:], timezone.localdate(turn.now).isoformat())
    else:
        window=interval(token,day(turn),cfg["weekend"])
        if window:
            first,last=window
            label=display(first) if first==last else f"{display(first)} – {display(last)}"
            body=f"Ориентируемся на {label}. Какие дни вам удобны?"
        else:
            body="Подскажите, пожалуйста, с какого по какое число вам удобно?"
    existing=turn.facts()
    if (turn.state.offer_id or start in existing or end in existing or turn.case.focus.get("recheck")
            or turn.case.focus.get("required_choice")):
        # No ambiguity can invalidate or refresh a previously selected offer.
        turn.message("assistant",body)
        return
    if proposal.patch:
        from . import sales
        from .sales_flow import values
        try:
            patch,hint=sales.validated_patch(turn.state,proposal.patch,timezone.localdate(turn.now))
            candidate=turn.project("fields",patch)
            if hint or values(candidate)!=existing|proposal.patch or not sales.missing(candidate):
                raise ValueError("dependent")
        except ValueError:
            turn.message("assistant",body)
            return
        if values(candidate)!=existing:
            turn.record_fields(patch,explicit=proposal.patch)
    if arrival:
        turn.case.focus["arrival_option"]=dict(turn.focus_item(arrival),epoch=turn.chat.epoch)
    if window:
        turn.case.focus["date_window"]=dict(window=[x.isoformat() for x in window],at=turn.now.timestamp(),
            epoch=turn.chat.epoch,version=str(turn.chat.version_id),source=turn.source_key(),event=turn.event_id)
    turn.extra["missing"]=turn.needed()
    if start in turn.extra["missing"]:
        turn.remember_question([end if arrival and end in turn.extra["missing"] else start])
    turn.message("assistant",body)

