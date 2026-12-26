"""Conservative local tool router for hotel availability questions.

A guest/LLM never selects the organization, writes a booking, supplies a trusted
tool result, or turns a quote/marketing description into stock. Structured
matches come from an allow-listed grammar; ambiguous conditions are clarified.
Only the server-bound read tool can authorize an occupancy statement.
"""
import re
from datetime import date, datetime, timedelta, timezone
from unicodedata import normalize
from . import concierge_evidence as evidence_tools, concierge_slots

MAX_TEXT = 800
MAX_NIGHTS = 30
TTL = 900
MAX_TOOL_AGE = 300
WORDS = {
    "standard_twin": (r"\b(?:standard\s+)?twin\b|\b(?:стандарт\s+)?твин\b", "Standard Twin"),
    "standard_double": (r"\b(?:standard\s+)?double\b|\b(?:стандарт\s+)?дабл\b", "Standard Double"),
    "comfort": (r"\bcomfort\b|\bкомфорт(?:а|е)?\b", "Comfort"),
    "family": (r"\bfamily\b|\bфэмили\b|\bсемейны[йех]\b", "Family"),
}
_MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")
_MONTH = r"(?:январ[ья]|феврал[ья]|марта?|апрел[ья]|ма[йя]|июн[ья]|июл[ья]|августа?|сентябр[ья]|октябр[ья]|ноябр[ья]|декабр[ья])"
_DATE = r"(?<!\w)(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\s+" + _MONTH + r"\s+\d{4})(?!\w)"
_SHORT = r"(?<!\w)(\d{1,2})\s*(?:[-–—]|по|до)\s*(\d{1,2})\s+(" + _MONTH + r")\s+(\d{4})(?!\w)"
_ROOM = r"\b(?:номер\w*|комнат\w*|размещен\w*|rooms?|accommodations?|stay|бөлмө\w*|коноккана\w*)\b"
_INTENT = r"\b(?:свобод\w*|доступност\w*|доступе?н\w*|наличи\w*|занят\w*|мест[ао]|availab\w*|vacan\w*|найдет\w*|найдут\w*|свободно|free|бош|барбы|sold\s+out|occupied|any\s+rooms?)\b"
_BOOK = r"\b(?:забронируй\w*|забронировать|бронируй\w*|отмени\w*|отменить|подтверди\w*|оплати\w*|брондо\w*|book\s+(?:me|it|a|the|this)|reserve\s+|cancel\s+|hold\s+(?:it|a|the))\b"
_GROUP = r"\b(?:дет(?:и|ей|ьми)|ребен\w*|ребенк\w*|ребят\w*|детьми|младен\w*|kids?|child\w*|infants?|bab(?:y|ies)|животн\w*|питом\w*|pets?|балдар\w*|бала\w*|balcon\w*|балкон\w*|смежн\w*|wheelchair|коляск\w*|sea\s+view|видом|кроват\w*|connecting)\b"
_NUMBER = r"(?:\d{1,2}|одного|один|двух|двоих|два|трех|троих|три|четырех|четверых|четыре|двое|трое|четверо|бир|эки|үч|төрт|беш|алты|жети|сегиз|one|two|three|four|five|six|seven|eight)"
_PEOPLE = r"(?<!\w)(" + _NUMBER + r")\s*(?:гост\w*|человек\w*|взросл\w*|персон\w*|guests?|adults?|people|persons?|конок\w*|киши\w*|адам\w*)(?!\w)|\b(?:на|для|for)\s+(двоих|троих|четверых|одного|one|two|three|four)\b|\bнас\s+(" + _NUMBER + r")\b"
_NUMBERS = {"одного": 1, "один": 1, "one": 1, "двух": 2, "двоих": 2, "два": 2, "two": 2,
            "трех": 3, "троих": 3, "три": 3, "three": 3, "четырех": 4, "четверых": 4, "четыре": 4, "four": 4}
_NUMBERS.update({"двое":2, "трое":3, "четверо":4, "бир":1, "эки":2, "үч":3, "төрт":4, "беш":5, "алты":6, "жети":7, "сегиз":8, "five":5,"six":6,"seven":7,"eight":8})
_SAFE = set(("есть ли у вас в вы на с со и по до за из к для от это пожалуйста а мне нам мы нужен нужна нужно нужны "
             "можно можно́ узнать скажите подскажите покажите проверь проверьте проверить хочу можно ли можно бы "
             "интересует интересуют какие какой сколько вариант варианты один одну одном номер номера номеров номеру "
             "комнаты комнату комнат заезд заезда выезд выезда дата даты дату ночи ночь ночей заехать выехать "
             "категория категории любой любая любые любого любая всех все весь весь период человека человек "
             "размещение проживания проживание доступность наличие наличии свободен свободна свободны свободный "
             "свободная свободные свободных доступен доступна доступны доступный доступные заняты занят занята места место "
             "добрый день здравствуйте привет спасибо отель отеле гостинице отеля такой эта этот та тот "
             "is are there any a an the room rooms check free availability available vacancy occupied "
             "i we would like to see if can you please from until to through for on in between and "
             "my dates date checkin checkout arrival departure category all any hotel stay thank you").split())
_SAFE.update(concierge_slots.SAFE_MORE.split())
_SAFE.update("я но просто же если иначе обязательно ли можно можно ли обойтись эти те же такой этот даты даты пожалуйста can could would just same but please болобу мүмкүнбү".split())
_SAFE.update("хотим нас найдется найдутся свободно что guests adults rooms менен аралыгында чейин бош бөлмө бөлмөсү бөлмөлөр бөлмөңүз барбы бар салам сураныч канча".split())
_NEED = {"arrival": "дату заезда", "departure": "дату выезда", "guests": "число гостей в одном номере",
         "category": "категорию (Standard Twin, Standard Double, Comfort или Family)"}


def _norm(x):
    s = " ".join(normalize("NFKC", x).casefold().replace("ё", "е").split())
    return re.sub(r"(?<!\w)(\d{4}-\d{2}-\d{2})-?(?:дан|ден|тан|тен|га|ге|ка|ке)(?!\w)", r"\1", s)


def _number(s):
    return int(s) if s.isascii() and s.isdigit() else _NUMBERS.get(s)


def _month(word):
    return next(i+1 for i, m in enumerate(_MONTHS) if word.startswith(m))


def _day(s):
    if "-" in s:
        return date.fromisoformat(s)
    if "." in s:
        day, month, year = map(int, s.split("."))
    else:
        day, month, year = s.split()
        day, month, year = int(day), _month(month), int(year)
    return date(year, month, day)


def _envelope(decision, reply, *, missing=(), context=None, source="none", checked_at=None):
    return dict(decision=decision, reply=reply, missing=list(missing), context=context,
                source=source, checked_at=checked_at)


def _clarify(fields, missing, reason=None):
    what = ", ".join(_NEED[k] for k in missing)
    return _envelope("clarify", (reason + " " if reason else "") + "Уточните " + what
                     + ". Формат запроса: «Есть ли Comfort с ГГГГ-ММ-ДД по ГГГГ-ММ-ДД для 2 гостей?»"
                     if what else reason, missing=missing, context=dict(fields))


def _unknown():
    return _envelope("unknown", "Не могу подтвердить наличие: нет актуальных проверенных данных "
                     "на этот запрос. Номер не забронирован. Актуальный остаток уточнит сотрудник.")


def _valid_context(context, today):
    # Only persisted server-local partial slots, never arbitrary operator or guest fields.
    src = context if type(context) is dict else {}
    out = {}
    for name in ("arrival", "departure"):
        s = src.get(name)
        if type(s) is str:
            try:
                if date.fromisoformat(s).isoformat() == s and date.fromisoformat(s) >= today:
                    out[name] = s
            except ValueError:
                pass
    if type(src.get("guests")) is int and 1 <= src["guests"] <= 8:
        out["guests"] = src["guests"]
    if isinstance(src.get("category"), str) and src["category"] in WORDS:
        out["category"] = src["category"]
    return out


def _slots(text, today, src):
    fields = dict(src)
    remaining = text
    cats = [k for k, (pat, _) in WORDS.items() if re.search(pat, text)]
    if len(cats) > 1:
        fields.pop("category", None)
        return fields, (["category"], "Провожу одну проверку за раз; выберите одну категорию или все.")
    if cats:
        fields["category"] = cats[0]
        remaining = re.sub(WORDS[cats[0]][0], " ", remaining)
    elif re.search(r"\b(любая|любой|все категории|без категории|any category|all categories)\b", text):
        fields.pop("category", None)
    people = [next(y for y in m if y is not None) for m in (x.groups() for x in re.finditer(_PEOPLE, remaining))]
    if not people and re.fullmatch(r"\s*[1-8]\s*", remaining) and src and "guests" not in src:
        people = [remaining.strip()]
        remaining = " "
    if people:
        n = _number(people[0])
        if len(people) != 1 or not n or not 1 <= n <= 8:
            fields.pop("guests", None)
            return fields, (["guests"], "Нужно одно общее число от 1 до 8.")
        fields["guests"] = n
        remaining = re.sub(_PEOPLE, " ", remaining)
    days = []
    try:
        short = re.search(_SHORT, remaining)
        if short:
            days = [date(int(short[4]), _month(short[3]), int(short[i])) for i in (1, 2)]
            remaining = remaining[:short.start()] + " " + remaining[short.end():]
        for m in re.finditer(_DATE, remaining):
            days.append(_day(m.group()))
        remaining = re.sub(_DATE, " ", remaining)
        relative = re.findall(r"\b(?:послезавтра|завтра|сегодня|tomorrow|today)\b", remaining)
        if relative:
            days.extend(today + timedelta(days={"сегодня":0, "today":0, "завтра":1, "tomorrow":1, "послезавтра":2}[w]) for w in relative)
            if len(relative) > 1 or len(relative) < len(days):
                raise ValueError("mixed_dates")
            remaining = re.sub(r"\b(?:послезавтра|завтра|сегодня|tomorrow|today)\b", " ", remaining)
        nights = re.findall(r"\b([0-9]{1,3})\s*(?:ночь|ночи|ночей|nights?)\b", remaining)
        if nights:
            if len(nights) != 1 or len(days) > 1 or not 1 <= int(nights[0]) <= MAX_NIGHTS:
                raise ValueError("duration")
            start = days[0] if days else date.fromisoformat(fields["arrival"])
            days = [start, start + timedelta(days=int(nights[0]))]
            remaining = re.sub(r"\b[0-9]{1,3}\s*(?:ночь|ночи|ночей|nights?)\b", " ", remaining)
        if len(days) == 2:
            fields.update(arrival=days[0].isoformat(), departure=days[1].isoformat())
        elif len(days) == 1:
            # A standalone second turn can fill the missing end; ambiguous corrections need both dates.
            end = bool(re.search(r"\b(?:выезд\w*|до|по|departure|until|checkout)\b", text))
            end = end or ("arrival" in src and "departure" not in src and not re.search(r"\b(?:с|заезд\w*|from)\b", text))
            fields["departure" if end else "arrival"] = days[0].isoformat()
        elif len(days) > 2:
            raise ValueError("multiple")
        left = re.findall(r"[\w]+", remaining)
        if any(any(c.isdigit() for c in w) for w in left):
            raise ValueError("unassigned_number")
        if fields.get("arrival") and fields["arrival"] < today.isoformat():
            raise ValueError("past")
        if "arrival" in fields and "departure" in fields:
            nights_count = (date.fromisoformat(fields["departure"]) - date.fromisoformat(fields["arrival"])).days
            if not 1 <= nights_count <= MAX_NIGHTS:
                raise ValueError("date_order")
    except (ValueError, KeyError, OverflowError, StopIteration):
        fields.pop("arrival", None); fields.pop("departure", None)
        return fields, (["arrival", "departure"], "Нужны две однозначные даты с годом, заезд не в прошлом и выезд через 1–30 ночей.")
    if any(w not in _SAFE for w in left):
        # Could be an unknown rate, room, an exception or an extra condition.
        # Do not drop it and answer a broader question. Do not echo raw guest text.
        fields.pop("category", None)
        return fields, (["category"], "Не могу проверить все условия этой формулировки. Используйте форму по датам или назовите одну категорию; особые условия уточнит сотрудник.")
    missing = [x for x in ("arrival", "departure", "guests") if x not in fields]
    return fields, (missing, None) if missing else None


def _fresh(stamp, now):
    if not isinstance(stamp, str):
        return None
    try:
        instant = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if instant.tzinfo and -30 <= (now - instant).total_seconds() <= MAX_TOOL_AGE:
            return instant
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _checked(data, q, now):
    if not isinstance(data, dict) or data.get("source") not in ("local_demo", "pms_snapshot"):
        return _unknown()
    if data.get("status") not in ("available", "unavailable") or any(
            type(data.get(k)) is not type(v) or data[k] != v for k, v in q.items() if k != "category"):
        return _unknown()
    stamp = data.get("checked_at")
    instant = _fresh(stamp, now)
    source = data["source"]
    asof = _fresh(data.get("data_as_of"), now) if source == "pms_snapshot" else instant
    if not instant or not asof or (asof - instant).total_seconds() > 30:
        return _unknown()
    cats = data.get("categories")
    if not isinstance(cats, list) or not 1 <= len(cats) <= len(WORDS):
        return _unknown()
    available = {}
    for row in cats:
        if type(row) is not dict:
            return _unknown()
        code = row.get("code")
        if not isinstance(code, str) or code not in WORDS or code in available or (q.get("category") and code != q["category"]):
            return _unknown()
        units, capacity = row.get("available_units"), row.get("capacity")
        if type(units) is not int or not 0 <= units <= 100000 or type(capacity) is not int or not 1 <= capacity <= 8:
            return _unknown()
        if units and capacity < q["guests"]:
            return _unknown()
        available[code] = units
    available_types = [WORDS[k][1] for k in WORDS if available.get(k, 0) > 0]
    if (data["status"] == "available") != bool(available_types):
        return _unknown()
    scope = WORDS[q["category"]][1] if q.get("category") else "категории из источника"
    reference = ("По учебному реестру на момент проверки" if source == "local_demo" else
                 "По снимку системы управления отелем от")
    intro = (f"{reference} {asof.strftime('%Y-%m-%d %H:%M %z')}: "
             f"с {q['arrival']} по {q['departure']}, гостей: {q['guests']} ({scope}): ")
    answer = ("свободные категории — " + ", ".join(available_types) + ".") if available_types else "среди проверенных категорий свободных подходящих номеров нет."
    boundary = ("Это не бронь и не данные отеля в реальном времени." if source == "local_demo" else
                "Это предварительный результат по выгрузке, а не бронь: наличие может измениться.")
    checked_rows=[{"code":r["code"],"label":WORDS[r["code"]][1],"capacity":r["capacity"],"available_units":r["available_units"]} for r in cats]
    details={**q,"source":source,"checked_at":stamp,"data_as_of":data["data_as_of"] if source=="pms_snapshot" else stamp,"categories":checked_rows}
    return {**_envelope(data["status"], intro + answer + " " + boundary + " Фактическое наличие подтвердит сотрудник.",
                        source=source, checked_at=stamp),
            "data_as_of": data["data_as_of"] if source == "pms_snapshot" else stamp,
            "details":details, "_evidence": (q, available_types, asof.strftime("%Y-%m-%d %H:%M %z"))}


def _respond(text, *, today, lookup, context=None, now=None, offer=None):
    """None delegates ordinary chat to its original handler. No provider or writes."""
    if type(text) is not str or not text.strip():
        return None
    s = _norm(text[:MAX_TEXT+1])
    has_cat = any(re.search(p, s) for p, _ in WORDS.values())
    room = bool(re.search(_ROOM, s))
    # The broad 'есть ли' alone would intercept questions such as 'Есть ли бассейн?'.
    explicit = bool(re.search(_INTENT, s) and (room or has_cat or re.search(r"\b(?:наличи\w*|доступност\w*|availability)\b", s)))
    explicit |= bool((room or has_cat) and (re.search(r"\b(?:есть\s+ли|any|свобод\w*|availab\w*)\b",s)
                                             or re.search(r"\bесть\b",s) and "?" in s))
    explicit |= bool(re.search(_INTENT, s) and re.search(_DATE + "|" + _SHORT, s) and re.search(_PEOPLE, s))
    explicit |= bool((room or has_cat) and re.search(_BOOK, s))
    # Keep the conversation around missing slots, not unrelated FAQ/new requests.
    follow = context is not None and (has_cat or re.search(_DATE+"|"+_SHORT+"|"+_PEOPLE, s)
              or re.search(r"\b(?:завтра|сегодня|выезд|заезд|категория|до|с|любой|любая)\b",s)
              or re.fullmatch(r"[1-8]", s))
    if offer is not None and context and all(k in context for k in ("arrival","departure","guests")) and not explicit:
        if re.search(r"\b(?:хочу|нужен|нужна|need|want|would like|керек)\b",s):
            follow=False
    price=bool(offer and re.search(concierge_slots.PRICE,s))
    more=bool(offer and re.search(concierge_slots.NEAR,s))
    explicit |= bool((price or more) and (room or has_cat or context is not None or re.search(_DATE,s)))
    if offer is not None and context is not None and re.search(concierge_slots.ADULTS_ONLY,s):
        follow=True
    package=concierge_slots.package_intent(s) if offer is not None else None
    explicit |= bool(package)
    if not (explicit or follow):
        return None
    if len(text) > MAX_TEXT:
        return _envelope("clarify", "Для проверки укажите только категорию, даты и число гостей.", missing=["arrival","departure","guests"])
    package_possible=bool(package and "?" in s and re.search(r"\b(?:можно|can|possible)\b",s) and not re.search(r"\b(?:забронируй\w*|бронируй\w*|book\s+me|reserve\s+it|оплати\w*|отмени\w*)\b",s))
    if (re.search(_BOOK, s) and not package_possible) or re.search(r"\b(?:оператор\w*|сотрудник\w*|человек(?:ом)?\s+из\s+отеля|agent|receptionist)\b",s):
        return _envelope("handoff", "Я могу только проверить наличие по доступному источнику. Бронирование "
                         "и его изменение подтверждает сотрудник. Никаких бронирований не создано.")
    if re.search(r"\b(?:номер|room)\s+(?:№\s*|no\.\s*|#\s*)?\d{1,4}(?![-.\d])\b", s):
        return _envelope("handoff", "Я могу проверить категорию, но не конкретный номер по его внутреннему номеру. Его статус уточнит сотрудник.")
    original=s
    adult_flag=nearby_flag=want_price=False
    preference=(context or {}).get("_rate","any") if offer is not None else "any"
    if preference not in ("any","standard"):
        preference="any"
    if package=="ambiguous":
        return _clarify(_valid_context(context,today),["category"],"Уточните, нужен ли вариант строго без пакета или любой допустимый тариф.")
    asked_package=bool(package or (context or {}).get("_package"))
    if package in ("any","standard"):
        preference=package
    if offer is not None:
        if package:
            s=concierge_slots.package_text(s)
            s=re.sub(_CASE_REF," ",s)
            if package_possible:
                s=re.sub(r"\b(?:забронировать|book|reserve)\b"," ",s)
        s,want_price,adult_flag,nearby_flag=concierge_slots.extras(s,context)
        if package:
            want_price=True
        if context and context.get("_adults") is True and re.search(_PEOPLE,s) and not re.search(concierge_slots.ADULT_COUNT,original) and not re.search(concierge_slots.ADULTS_ONLY,original):
            adult_flag=False  # changed composition needs fresh confirmation
    if re.search(_GROUP, s) or re.search(r"\b(?:[2-9]|[1-9][0-9]|два|две|два|несколько|two|three|multiple)\s+(?:номер\w*|комнат\w*|rooms?)\b",s):
        return _envelope("handoff", "Реестр проверяет один номер для указанного числа гостей, без дополнительных условий. "
                         "Для группы, детей или специальных требований необходима проверка сотрудником.")
    fields, missing = _slots(s, today, _valid_context(context, today))
    if missing:
        if offer is not None:
            fields.update(_adults=adult_flag,_price=want_price,_nearby=nearby_flag,_rate=preference,_package=asked_package)
        response=_clarify(fields,*missing)
        if asked_package or preference=="standard":
            response.update(rate_preference=preference,package_question=asked_package)
        return response
    q = {**fields,"category":fields.get("category")}
    return _run(q,today=today,lookup=lookup,offer=offer,now=now,adults_only=adult_flag,nearby=nearby_flag,
                want_price=want_price,rate_preference=preference,package_question=asked_package)


def _run(q, *, today, lookup, offer=None, now=None, adults_only=False, nearby=False, want_price=False, rate_preference="any", package_question=False):
    clock=now or datetime.now(timezone.utc)
    try:
        flags={"adults_only":adults_only,"nearby":nearby}
        if rate_preference=="standard":
            flags["rate_preference"]="standard"
        raw=offer(**q,**flags) if offer else lookup(**q)
    except (ValueError,OSError,TimeoutError,LookupError,RuntimeError):
        raw=None
    result=_checked(raw,q,clock)
    if offer:
        if "details" in result:
            result["details"]=evidence_tools.enrich(result["details"],raw,clock,
                       adults_only=adults_only,nearby=nearby,labels={k:v[1] for k,v in WORDS.items()},today=today)
        if "details" in result:
            evidence_tools.apply_preference(result["details"],raw,rate_preference,package_question)
        result.update(rate_preference=rate_preference,package_question=package_question)
        # A completed query can be refined. Store parameters only, never truth/price.
        result["context"]={k:v for k,v in q.items() if v is not None}
        result["context"].update(_adults=adults_only,_nearby=nearby,_price=want_price,_rate=rate_preference,_package=package_question)
    return result


def respond_query(query, *, today, lookup, offer=None, now=None, locale="ru"):
    """A strictly typed form uses exactly the same evidence check as natural language."""
    if type(query) is not dict or not {"arrival","departure","guests","category"}<=set(query)<={
            "arrival","departure","guests","category","adults_only","nearby","rate_preference"}:
        raise ValueError("query")
    guests=query["guests"];cat=query["category"]
    if type(guests) is not int or not 1<=guests<=8 or cat is not None and (not isinstance(cat,str) or cat not in WORDS):
        raise ValueError("query")
    adults=query.get("adults_only",False);nearby=query.get("nearby",False)
    if type(adults) is not bool or type(nearby) is not bool:
        raise ValueError("query")
    preference=query.get("rate_preference","any")
    if preference not in ("any","standard"):
        raise ValueError("rate_preference")
    start,end=query["arrival"],query["departure"]
    if any(not isinstance(d,str) or len(d)!=10 for d in (start,end)):
        raise ValueError("date")
    d0,d1=date.fromisoformat(start),date.fromisoformat(end)
    if d0.isoformat()!=start or d1.isoformat()!=end or d0<today or not 1<=(d1-d0).days<=MAX_NIGHTS:
        raise ValueError("date")
    q={k:query[k] for k in ("arrival","departure","guests","category")}
    return _render(_run(q,today=today,lookup=lookup,offer=offer,now=now,adults_only=adults,nearby=nearby,rate_preference=preference),locale)


def _language(text, context):
    s = _norm(text) if isinstance(text, str) else ""
    if re.search(r"\b(?:бош|бөлмө\w*|конок\w*|барбы|киши\w*|саламатсыз\w*|салам|пакетсиз|милдетт\w*)\b|[ңөү]", s):
        return "ky"
    if re.search(r"\b(?:is|are|any|rooms?|available|guests?|booking|book|from|for|please)\b", s) and not re.search(r"[а-я]",s):
        return "en"
    if not re.search(r"[а-я]",s) and len(re.findall(r"\b[a-z]{2,}\b",s))>=2:
        return "en"
    if not re.search(r"[а-я]",s) and isinstance(context,dict) and context.get("_locale") in ("en","ky"):
        return context["_locale"]
    return "ru"


def respond(text, *, today, lookup, context=None, now=None, offer=None, locale=None):
    """Use source-only evidence; translate templates, never invent availability."""
    result=_respond(text,today=today,lookup=lookup,context=context,now=now,offer=offer)
    if result is None:
        return None
    return _render(result,locale or _language(text,context))


def _render(result,locale):
    if locale not in ("ru","en","ky"):
        raise ValueError("language")
    if result["context"] is not None:
        result["context"]["_locale"] = locale
    evidence = result.pop("_evidence",None)
    extra=evidence_tools.explain(result.get("details"),locale,{k:v[1] for k,v in WORDS.items()}) if "quotes" in (result.get("details") or {}) else ""
    policy=evidence_tools.explain_preference(result,locale)
    extra=" ".join(x for x in (extra,policy) if x)
    if locale == "ru":
        return {**result,"reply":result["reply"]+(" "+extra if extra else "")}
    decision = result["decision"]
    if decision in ("available", "unavailable") and evidence:
        q, available, asof = evidence
        if locale == "en":
            label = "Training inventory" if result["source"]=="local_demo" else "Hotel-management snapshot"
            finding = "available categories: " + ", ".join(available) if available else "no suitable room in the checked categories"
            reply = (f"{label} as of {asof}, {q['arrival']} to {q['departure']} ({q['guests']} guests): {finding}. "
                     "This is a read-only check, not a booking. Confirm current availability with the hotel.")
        else:
            label = "Окуу базасы" if result["source"]=="local_demo" else "Мейманкананын маалымат көчүрмөсү"
            finding = "бош категориялар: "+", ".join(available) if available else "текшерилген категорияларда ылайыктуу бош бөлмө жок"
            reply = (f"{label} ({asof}): {q['arrival']} — {q['departure']}, конок саны: {q['guests']}; {finding}. "
                     "Бул текшерүү гана, бронь эмес. Учурдагы маалыматты кызматкерден тактаңыз.")
    elif decision == "unknown":
        reply = ("I cannot verify fresh availability for these dates. No room has been booked. Please check with a staff member."
                 if locale=="en" else "Бул даталарга бош бөлмө бар экенин тактай албайм. Бронь түзүлгөн жок. Кызматкерден тактаңыз.")
    elif decision == "handoff":
        reply = ("These conditions or a booking need a staff member. This check has not reserved a room."
                 if locale=="en" else "Мындай шарттарды же бронду кызматкер такташы керек. Бул текшерүү бөлмөнү брондобойт.")
    else:
        names = ({"arrival":"arrival date","departure":"departure date","guests":"guest count for one room",
                  "category":"one supported category, or any category"}
                 if locale=="en" else {"arrival":"келүү датасы","departure":"кетүү датасы","guests":"бир бөлмөдөгү коноктордун саны",
                                     "category":"бир категория же бардык категориялар"})
        what = ", ".join(names[k] for k in result["missing"] if k in names)
        reply = (("Please clarify: " + what + ". Use YYYY-MM-DD dates and one room for 1–8 guests.") if locale=="en" else
                 ("Тактап коюңуз: " + what + ". Даталарды ЖЖЖЖ-АА-КК түрүндө, бир бөлмөгө 1–8 конок деп жазыңыз."))
    return {**result, "reply":reply+(" "+extra if extra else "")}


def _stay_tool(tenant,version=None):
    from django.db import DatabaseError, transaction
    from .stay_options import evaluate
    def run(**kw):
        try:
            with transaction.atomic():
                return evaluate(tenant,version=version,**kw)
        except DatabaseError:
            return None
    return run


def _read_tool(tenant):
    """Bind organization from the outer tenant transaction, never from text or model."""
    from django.db import DatabaseError, transaction
    from axon.inventory import lookup
    def read(**kw):
        try:
            # A failed SQL statement otherwise poisons the enclosing message transaction.
            with transaction.atomic():
                return lookup(tenant, **kw)
        except DatabaseError:
            return None
    return read


_CASE_REF = r"\b(?:на\s+(?:эти(?:\s+же)?|указанные|те\s+же)\s+даты|по\s+(?:моей|этой)\s+заявке|(?:these|those|same)\s+dates)\b"


def case_slots(facts, hidden=()):
    """Public fields of THIS active case only; no contact, prices, guest names or cross-case lookup."""
    fields = {k:v for k,v in facts.items() if k in (
        "check_in", "check_out", "adults", "children_ages", "rooms", "category", "guest_count") and k not in hidden}
    # A one-room total is not evidence of adjacent units or children's rate/capacity policy.
    children = fields.get("children_ages")
    if any(k in hidden and k in facts for k in ("rooms", "children_ages", "category")):
        return None
    if fields.get("rooms", 1) != 1 or children not in (None, "", "none", []):
        return None
    slots = {k:fields[f] for f,k in (("check_in","arrival"),("check_out","departure"),
                                       ("guest_count","guests")) if f in fields}
    if "guests" not in slots and children in ("none", []) and type(fields.get("adults")) is int:
        slots["guests"] = fields["adults"]
    if fields.get("category") is not None:
        label = fields["category"]
        if not isinstance(label,str):
            return None
        codes = [code for code,(pattern,_) in WORDS.items() if re.fullmatch(pattern,_norm(label))]
        if len(codes) != 1:
            return None
        slots["category"] = codes[0]
    return slots


def ordinary_opening(text, today):
    """Narrow, web-only local clarification for a straightforward room request.

    No dates, no price, no persistence of guest fields. Unsupported utterances
    still go to the existing model; this is not a replacement conversation LLM.
    """
    s=_norm(text)
    if not 0<len(s)<=240:
        return None
    locale=_language(s,None)
    s=re.sub(r"^(?:добрый день|добрый вечер|здравствуйте|привет|hello|hi|саламатсызбы|саламатсыздарбы|салам)[,!.?\s]+","",s)
    s=s.strip(" .!?")
    if locale=="ru":
        m=re.fullmatch(r"(?:(?:я|мы)\s+)?(?:хочу|хотим|нужен|нужна|нужно|ищу|ищем)\s+(?:один\s+)?(?:номер|комнату)(?:\s+(?:на|для)\s+("+_NUMBER+r")(?:\s+(гост\w*|человек\w*|взросл\w*))?)?",s)
        if not m:
            return None
        val,kind=m.groups()
        adult=bool(kind and kind.startswith("взросл"))
    elif locale=="en":
        m=re.fullmatch(r"(?:(?:i|we)\s+)?(?:want|need|would like)\s+(?:a|one)\s+room(?:\s+for\s+("+_NUMBER+r")(?:\s+(guests?|adults?|people))?)?",s)
        if not m:
            return None
        val,kind=m.groups()
        adult=bool(kind and kind.startswith("adult"))
    else:
        m=re.fullmatch(r"(?:("+_NUMBER+r")\s+(конок\w*|адам\w*|чоң\s+киши\w*|киши\w*)\s+)?(?:бир\s+)?бөлмө\s+керек",s)
        if not m:
            return None
        val,kind=m.groups()
        adult=bool(kind and kind.startswith("чоң"))
    guests=_number(val) if val else None
    if val and (guests is None or not 1<=guests<=8):
        return None
    ctx={"_adults":adult}
    if guests:
        ctx["guests"]=guests
    missing=["arrival","departure"]+([] if guests else ["guests"])
    return _render(_clarify(ctx,missing),locale)


def process_turn(turn, text):
    """After guest-session, message, dedupe and ownership checks; before any LLM call."""
    from django.conf import settings
    from django.utils import timezone as tz
    if (not getattr(settings, "AXON_GUEST_AVAILABILITY", False) or turn.actor or turn.origin
            or turn.reply_event or turn.chat.version.profile.code != "hotel" or turn.case.stage not in ("intake","offered")):
        return False
    item = turn.case.focus.pop("inventory_question", None)
    ctx = None
    if type(item) is dict and 0 <= int(turn.now.timestamp())-item.get("at",0) < TTL and item.get("seq")==turn.state.seq:
        if not turn.external_channel or (item.get("event") and turn.question_delivered(item["event"])):
            ctx = item.get("slots")
    package=concierge_slots.package_intent(_norm(text))
    durable=turn.case.focus.get("stay_rate_preference")
    held_standard=isinstance(durable,dict) and durable.get("value")=="standard"
    if package=="any":
        # Only the explicit new wording withdraws a prior no-package preference.
        turn.case.focus.pop("stay_rate_preference",None)
        held_standard=False
    if held_standard and ctx is not None:
        ctx={**ctx,"_rate":"standard"}
    referenced = (re.search(_CASE_REF, _norm(text)) and re.search(_INTENT, _norm(text))) or (package and not ctx and bool(turn.facts()))
    if not ctx and held_standard and not referenced:
        # The preference survives a failed quote and unrelated conversation; do
        # not bind a new request to old dates unless explicitly referring back.
        if package:
            old=durable.get("stay")
            ctx={**(old if isinstance(old,dict) else {}),"_rate":"standard"}
        elif re.search(_INTENT,_norm(text)) or re.search(concierge_slots.PRICE,_norm(text)):
            ctx={"_rate":"standard"}
    if referenced:
        # A reference can reuse public, validated fields; it cannot silently drop a special request.
        facts = case_slots(turn.facts(), turn.hidden)
        if facts is None:
            result = _envelope("handoff", "Для условий этой заявки нужна проверка сотрудником. Бронирование не выполнено.")
        else:
            if package and "guests" in facts and turn.facts().get("children_ages") in ("none",[]):
                facts["_adults"]=True
            if held_standard:
                facts["_rate"]="standard"
                if not facts.get("arrival") and isinstance(durable.get("stay"),dict):
                    facts={**durable["stay"],**facts}
            wording = re.sub(_CASE_REF, " ", _norm(text))
            result = respond(wording, today=tz.localdate(), now=turn.now, context={**facts, **(ctx or {})},
                             lookup=lambda **q: _read_tool(turn.tenant)(**q),
                             offer=lambda **q: _stay_tool(turn.tenant,turn.chat.version)(**q))
            if result is None:
                result = respond("Проверь наличие номеров. " + wording, today=tz.localdate(), now=turn.now,
                                 context={**facts, **(ctx or {})}, lookup=lambda **q: _read_tool(turn.tenant)(**q),
                             offer=lambda **q: _stay_tool(turn.tenant,turn.chat.version)(**q))
    else:
        result = respond(text, today=tz.localdate(), now=turn.now, context=ctx,
                         lookup=lambda **q: _read_tool(turn.tenant)(**q),
                             offer=lambda **q: _stay_tool(turn.tenant,turn.chat.version)(**q))
    if result is None and not turn.external_channel and not ctx and not turn.facts():
        import os
        if os.getenv("LAB_WEB_ONLY")=="1":
            result=ordinary_opening(text,tz.localdate())
    if result is None:
        return False
    if package=="standard" or (held_standard and result.get("rate_preference")=="standard"):
        previous=durable.get("stay",{}) if held_standard else {}
        current=_valid_context(result.get("context"),tz.localdate())
        # Persist only public validated slots. Missing slots do not unlock package pricing.
        stay=current if current else (previous if isinstance(previous,dict) else {})
        turn.case.focus["stay_rate_preference"]={"value":"standard","stay":stay}
    if result["context"] is not None:
        turn.case.focus["inventory_question"] = {"at":int(turn.now.timestamp()), "seq":turn.state.seq,
                                                 "slots":result["context"],"event":turn.event_id}
    note = {k:result[k] for k in ("decision","missing","source","checked_at")}
    if result.get("data_as_of"):
        note["data_as_of"] = result["data_as_of"]
    if result.get("details"):
        note["details"] = result["details"]
    if result.get("rate_preference"):
        note["rate_preference"]=result["rate_preference"]
    requested=_valid_context(result.get("context"),tz.localdate())
    if requested:
        note["requested_stay"]=requested
        note["adults_only"]=bool(result["context"].get("_adults") is True)
    turn.trace["availability"] = note
    turn.extra["availability"] = note
    turn.message("assistant", result["reply"])
    if turn.external_channel:
        from .core.common import digest
        note["body_digest"]=digest(turn.extra.get("reply", result["reply"]))
    turn.extra["available_actions"] = ["message", "handoff"]
    if result["decision"] == "handoff":
        turn.handoff("inventory_needs_staff")
    return True


def delivery_current(tenant, version, note, body, now):
    """Revalidate a delayed channel answer before its first dispatch.

    If inventory, supplier freshness, price publication or alternatives changed,
    do not send the obsolete stored message. A read-only answer makes no promise.
    """
    from .core.common import digest
    if not isinstance(note,dict) or note.get("body_digest")!=digest(body):
        return False
    if note.get("decision") in ("clarify","unknown"):
        return True
    old=note.get("details")
    if not isinstance(old,dict) or not _fresh(old.get("checked_at"),now) or not _fresh(old.get("data_as_of"),now):
        return False
    def semantic(value):
        if isinstance(value,dict):
            return {k:semantic(v) for k,v in value.items() if k not in ("checked_at","data_as_of","valid_until")}
        if isinstance(value,list):
            return [semantic(v) for v in value]
        return value
    def fresh_quotes(detail):
        for row in [*detail.get("quotes",[]),*(a["quote"] for a in detail.get("alternatives",[]))]:
            if row.get("status")=="priced":
                expiry=evidence_tools._moment(row.get("valid_until"))
                if not expiry or expiry<=now:
                    return False
        return all(_fresh(a.get("checked_at"),now) and _fresh(a.get("data_as_of"),now)
                   for a in detail.get("alternatives",[]))
    from django.utils import timezone as tz
    try:
        if not fresh_quotes(old):
            return False
        q={k:old[k] for k in ("arrival","departure","guests","category","adults_only","nearby")}
        if "rate_preference" in old:
            q["rate_preference"]=old["rate_preference"]
        current=respond_query(q,today=tz.localdate(now),lookup=_read_tool(tenant),offer=_stay_tool(tenant,version),now=now)
        if current.get("details") and old.get("package_question"):
            current["details"]["package_question"]=True
        return (current.get("decision")==note["decision"] and current.get("details") is not None
                and semantic(current["details"])==semantic(old))
    except (TypeError,ValueError,RuntimeError,KeyError,OverflowError):
        return False
