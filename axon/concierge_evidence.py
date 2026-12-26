"""Validate and render *additional* read-only stay evidence. No provider, ORM, or writes.

An availability result is not itself evidence of a price. Every amount and
alternative is bound to the validated stay, occupancy, source and freshness.
Unknown/malformed optional evidence may be omitted, never upgraded to a result.
"""
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

_AMOUNT = re.compile(r"(?:0|[1-9][0-9]{0,10})\.[0-9]{2}\Z")
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")


def _moment(value):
    if not isinstance(value,str):
        return None
    try:
        result=datetime.fromisoformat(value.replace("Z","+00:00"))
        return result if result.tzinfo else None
    except (ValueError,TypeError,OverflowError):
        return None


def _fresh(value, now):
    stamp=_moment(value)
    return stamp if stamp and -30 <= (now-stamp).total_seconds() <= 300 else None


def _nights(q):
    return (date.fromisoformat(q["departure"])-date.fromisoformat(q["arrival"])).days


def _money(value):
    if isinstance(value,str) and _AMOUNT.fullmatch(value):
        try:
            amount=Decimal(value)
            if amount>0:
                return amount
        except InvalidOperation:
            pass
    return None


def _unknown(code, nights, checked, status="unknown", reason="no_verified_quote"):
    return {"category":code,"status":status,"reason":reason,"source":"none","currency":None,"nights":nights,
            "options":[],"profile_version":None,"checked_at":checked,"valid_until":None}


def quote(entry, row, q, source, checked, now, adults_only):
    code=row["code"];nights=_nights(q)
    if row["available_units"]<=0:
        return _unknown(code,nights,checked,"unavailable","not_available")
    if not adults_only:
        return _unknown(code,nights,checked,reason="composition_unknown")
    if source!="local_demo" or not isinstance(entry,dict):
        return _unknown(code,nights,checked)
    if (entry.get("category")!=code or entry.get("status")!="priced" or entry.get("source")!=source
            or entry.get("currency")!="KGS" or type(entry.get("nights")) is not int or entry["nights"]!=nights
            or type(entry.get("profile_version")) is not int or entry["profile_version"]<=0):
        return _unknown(code,nights,checked)
    stamp=_fresh(entry.get("checked_at"),now);expiry=_moment(entry.get("valid_until"))
    if not stamp or not expiry or not now<expiry<=stamp+timedelta(seconds=300):
        return _unknown(code,nights,checked)
    raw=entry.get("options")
    if not isinstance(raw,list) or not 1<=len(raw)<=25:
        return _unknown(code,nights,checked)
    options=[];seen=set()
    for opt in raw:
        if not isinstance(opt,dict):
            return _unknown(code,nights,checked)
        rate=opt.get("rate_id");total=_money(opt.get("total"));base=opt.get("basis")
        nightly=opt.get("nightly_amount")
        if (not isinstance(rate,str) or not _CODE.fullmatch(rate) or rate in seen or total is None
                or opt.get("currency")!="KGS" or base not in ("nightly","package")
                or type(opt.get("night_count")) is not int or opt["night_count"]!=nights):
            return _unknown(code,nights,checked)
        if base=="nightly" and (_money(nightly) is None or _money(nightly)*nights!=total):
            return _unknown(code,nights,checked)
        if base=="package" and nightly is not None:
            return _unknown(code,nights,checked)
        campaign=opt.get("campaign")
        if campaign is not None and (not isinstance(campaign,str) or not _CODE.fullmatch(campaign)):
            return _unknown(code,nights,checked)
        seen.add(rate)
        # Do not echo arbitrary labels/terms from sources as new public claims. Rate
        # identifier and currency/amount/basis are the verified quantitative contract.
        options.append({"rate_id":rate,"total":opt["total"],"currency":"KGS","basis":base,
                        "nightly_amount":nightly,"night_count":nights,"campaign":campaign,
                        "label": rate,"terms": "", "rate_kind":opt.get("rate_kind") if opt.get("rate_kind") in ("standard","package") else None})
    return {"category":code,"status":"priced","reason":"priced","source":source,"currency":"KGS",
            "nights":nights,"options":options,"profile_version":entry["profile_version"],
            "checked_at":entry["checked_at"],"valid_until":entry["valid_until"]}


def enrich(details, raw, now, *, adults_only, nearby, labels, today):
    source=details["source"];checked=details["checked_at"]
    q={k:details[k] for k in ("arrival","departure","guests","category")}
    quotes=raw.get("quotes")
    lookup={}
    if isinstance(quotes,list) and len(quotes)<=len(labels):
        for e in quotes:
            if not isinstance(e,dict) or not isinstance(e.get("category"),str) or e["category"] in lookup:
                lookup={};break
            lookup[e["category"]]=e
    details["adults_only"]=adults_only
    details["nearby"]=nearby
    details["quotes"]=[quote(lookup.get(r["code"]),r,q,source,checked,now,adults_only) for r in details["categories"]]
    alternatives=[]
    raw_alts=raw.get("alternatives")
    if not isinstance(raw_alts,list) or len(raw_alts)>6:
        raw_alts=[]
    if any(r["available_units"]>0 for r in details["categories"]):
        raw_alts=[]  # alternatives for unavailable requested stay only
    seen=set()
    for a in raw_alts:
        if not isinstance(a,dict):
            continue
        code=a.get("category");kind=a.get("kind");units=a.get("available_units")
        if (not isinstance(code,str) or code not in labels or kind not in ("category","dates")
                or type(units) is not int or not 1<=units<=100000 or type(a.get("guests")) is not int or a["guests"]!=q["guests"]
                or a.get("source")!=source or not _fresh(a.get("checked_at"),now)):
            continue
        if source=="pms_snapshot" and not _fresh(a.get("data_as_of"),now):
            continue
        start,end=a.get("arrival"),a.get("departure")
        if not isinstance(start,str) or not isinstance(end,str):
            continue
        try:
            d0,d1=date.fromisoformat(start),date.fromisoformat(end)
            s=(d0-date.fromisoformat(q["arrival"])).days
            t=(d1-date.fromisoformat(q["departure"])).days
            if d0.isoformat()!=start or d1.isoformat()!=end or d0<today or d1-d0!=timedelta(days=_nights(q)) or s!=t:
                continue
        except (ValueError,OverflowError,TypeError):
            continue
        if kind=="category" and (s!=0 or not q["category"] or code==q["category"]):
            continue
        if kind=="dates" and (not nearby or s==0 or abs(s)>3 or q["category"] and code!=q["category"]):
            continue
        key=(code,start,end)
        if key in seen:
            continue
        seen.add(key)
        aq={"arrival":start,"departure":end,"guests":a["guests"],"category":code}
        record={**aq,"kind":kind,"label":labels[code],"available_units":units,
                "source":source,"checked_at":a["checked_at"],
                "data_as_of":a.get("data_as_of") if source=="pms_snapshot" else a["checked_at"],
                "quote":quote(a.get("quote"),{"code":code,"available_units":units},aq,source,a["checked_at"],now,adults_only)}
        alternatives.append(record)
    details["alternatives"]=alternatives
    details["price_scope"]="local_demo" if any(r["status"]=="priced" for r in details["quotes"]) or any(
        a["quote"]["status"]=="priced" for a in alternatives) else "none"
    return details


def explain(details, locale, labels):
    """Three language templates over validated evidence, never a model-generated amount."""
    if not details:
        return ""
    lines=[]; prices=[]
    for q in details.get("quotes",[]):
        if q["status"]!="priced":
            continue
        amounts=", ".join(f'{p["total"]} KGS' for p in q["options"])
        prices.append(f'{labels[q["category"]]}: {amounts}')
    if prices:
        titles={"ru":"Учебные варианты за весь заезд (тарифы перечислены, не выбраны):",
                "en":"Training prices for the entire stay (options, not a selected rate):",
                "ky":"Бүт мөөнөткө окуу баалары (варианттар, тариф тандалган эмес):"}
        lines.append(titles[locale]+" "+"; ".join(prices)+".")
    elif any(r.get("available_units",0)>0 for r in details["categories"]):
        reason="composition_unknown" if not details.get("adults_only") else "unverified"
        titles=({"ru":"Для расчёта уточните, все ли гости взрослые. Цена не подтверждена.",
                 "en":"Please confirm all guests are adults for a price check. Price not verified.",
                 "ky":"Бааны текшерүү үчүн бардык коноктор чоң кишиби, тактаңыз. Баа ырасталган жок."} if reason=="composition_unknown" else
                {"ru":"Проверенной цены для этих условий нет. Уточните у сотрудника.",
                 "en":"No verified price for these conditions. Please check with staff.",
                 "ky":"Бул шарттарга ырасталган баа жок. Кызматкерден тактаңыз."})
        lines.append(titles[locale])
    alternatives=details.get("alternatives",[])
    if alternatives:
        title={"ru":"Проверенные варианты (не бронь):","en":"Checked alternatives (not a booking):",
               "ky":"Текшерилген башка варианттар (бронь эмес):"}[locale]
        lines.append(title+" "+"; ".join(f'{a["label"]}, {a["arrival"]} – {a["departure"]}' for a in alternatives)+".")
        if locale=="ru":
            lines.append("Условия альтернатив нужно проверить заново при выборе.")
        elif locale=="en":
            lines.append("Recheck an alternative before choosing it.")
        else:
            lines.append("Вариантты тандоодон мурун кайра текшериңиз.")
    return " ".join(lines)


def package_evidence(raw, source):
    """Demo campaign policy and actual-hotel unknown must not be conflated."""
    if source=="local_demo" and isinstance(raw,dict) and raw.get("package_source")=="local_demo":
        policy=raw.get("package_policy");reason=raw.get("package_reason")
        allowed={"mandatory":"exclusive_fixture","optional":"regular_permitted"}
        if isinstance(policy,str) and policy in allowed and allowed[policy]==reason:
            return {"package_policy":policy,"package_source":"local_demo","package_reason":reason}
    return {"package_policy":"unknown","package_source":"none","package_reason":"not_verified"}


def apply_preference(details, raw, preference, asked):
    details.update(package_evidence(raw,details["source"]))
    details.update(rate_preference=preference,package_question=bool(asked))
    details["availability_reason"]=("capacity" if all(r["capacity"]<details["guests"] for r in details["categories"])
                                    else ("checked" if any(r["available_units"] for r in details["categories"]) else "no_units"))
    for row in details.get("quotes",[]):
        row.update(package_evidence(raw,details["source"]))
        if preference=="standard" and row.get("status")=="priced":
            if details["package_policy"]!="optional" or any(r.get("rate_kind")!="standard" for r in row["options"]):
                row.update(status="unknown",reason="regular_rate_unverified",source="none",currency=None,
                           options=[],profile_version=None,valid_until=None)
    for alt in details.get("alternatives",[]):
        # An alternative stay needs its own policy evidence; never reuse the original
        # package policy for a different date or category.
        original=next((x for x in raw.get("alternatives",[]) if isinstance(x,dict) and all(
            x.get(k)==alt.get(k) for k in ("category","arrival","departure","guests"))),{}) if isinstance(raw.get("alternatives"),list) else {}
        quote_row=alt.get("quote",{})
        alt.update(package_evidence(original if original.get("package_source") else original.get("quote"),alt["source"]))
        quote_row.update({k:alt[k] for k in ("package_policy","package_source","package_reason")})
        if preference=="standard" and quote_row.get("status")=="priced":
            if alt["package_policy"]!="optional" or any(r.get("rate_kind")!="standard" for r in quote_row["options"]):
                quote_row.update(status="unknown",reason="regular_rate_unverified",source="none",currency=None,
                                 options=[],profile_version=None,valid_until=None)
    details["price_scope"]="local_demo" if any(r["status"]=="priced" for r in details["quotes"]) or any(
        a["quote"]["status"]=="priced" for a in details["alternatives"]) else "none"
    return details


def explain_preference(result, locale):
    details=result.get("details") or {}
    pref=result.get("rate_preference") or details.get("rate_preference")
    if pref!="standard" and not result.get("package_question") and not details.get("package_question"):
        return ""
    if result.get("decision")=="clarify":
        return {"ru":"Даты менять не нужно: укажите исходные даты, категорию и число гостей для проверки пакета.",
                "en":"Keep your original dates; provide them, the category and guest count to check package rules.",
                "ky":"Даталарды өзгөртүүнүн кереги жок: пакетти текшерүү үчүн баштапкы даталарды, категорияны жана конок санын жазыңыз."}[locale]
    policy=details.get("package_policy","unknown")
    text={
        "mandatory":{"ru":"По учебным правилам на эти условия действует только пакет. Возможность проживания без пакета в реальном отеле не подтверждена; уточнит сотрудник.",
                     "en":"The training rules permit only a package for these conditions. A room-only stay at the real hotel is not verified; please check with staff.",
                     "ky":"Окуу эрежеси боюнча бул шарттарда пакет гана каралган. Чыныгы мейманканада пакетсиз жашоо мүмкүн экени ырасталган жок; кызматкерден тактаңыз."},
        "optional":{"ru":"Учебные правила разрешают обычный тариф. Наличие и подтверждённая цена проверяются отдельно; это не разрешение от реального отеля.",
                    "en":"The training policy permits a regular rate. Availability and verified price are checked separately; this is not real-hotel authorization.",
                    "ky":"Окуу эрежеси кадимки тарифке уруксат берет. Бош бөлмө жана ырасталган баа өзүнчө текшерилет; бул чыныгы мейманкананын уруксаты эмес."},
        "unknown":{"ru":"Правила продажи без пакета не подтверждены. Те же даты и состав можно передать сотруднику для уточнения; гарантий и цены нет.",
                   "en":"Room-only sales rules are not verified. Staff can review the same dates and party; no guarantee or price is confirmed.",
                   "ky":"Пакетсиз сатуу эрежелери ырасталган жок. Ушул эле даталарды жана коноктордун курамын кызматкер тактай алат; кепилдик же баа ырасталган эмес."}
    }[policy][locale]
    if details.get("availability_reason")=="capacity":
        capacity=max(r["capacity"] for r in details["categories"])
        text+=" "+{"ru":f"Отдельно: выбранная категория рассчитана максимум на {capacity} гостей, а вас {details['guests']}. Категорию и число гостей я не меняю.",
                   "en":f"Separately, the selected category fits at most {capacity}, but you have {details['guests']} guests. I have not changed the category or party.",
                   "ky":f"Өзүнчө: тандалган категория эң көп {capacity} конокко ылайыктуу, сиздер {details['guests']} кишисиздер. Категорияны жана конок санын өзгөрткөн жокмун."}[locale]
    return text
