"""Bounded read-only alternatives and sourced full-stay estimates.

Inventory is checked independently, never inferred from a catalog price. The only
priced source is the approved *synthetic* hotel rate catalog. Supplier snapshots
provide room availability only; there is no live pricing/booking adapter here.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.utils import timezone

from . import inventory, quote_policy
from .core.common import digest
from .extensions import sales
from .models import Profile, ProfileVersion


MAX_ALTERNATIVES = 6
MAX_OPTIONS = 5
PRICE_TTL = timedelta(minutes=5)  # display freshness, not a reserved tariff
CATEGORY_TERMS = {"standard_twin":"Twin", "standard_double":"Double",
                  "comfort":"Comfort", "family":"Family"}


def _profile(tenant, version):
    """Select one immutable, tenant-scoped active price publication."""
    obj = (Profile.objects.filter(tenant=tenant, code="hotel", active__isnull=False)
           .select_related("active").first())
    if not obj:
        return None, "profile_unavailable"
    active = obj.active
    if version is not None and (not isinstance(version, ProfileVersion) or
            (version.pk, version.tenant_id, version.profile_id) !=
            (active.pk, tenant.pk, obj.pk)):
        return None, "profile_changed"
    if (active.tenant_id != tenant.pk or active.profile_id != obj.pk
            or active.digest != digest(active.config)):
        return None, "profile_unavailable"
    try:
        sales.validate("hotel",active.config)
        if sales.service_id(active.config) != "exely" or active.config["profile"]["currency"] != "KGS":
            return None,"profile_unavailable"
    except (ValueError, TypeError, KeyError, OverflowError):
        return None,"profile_unavailable"
    return active,None


def _price(row, evidence, publication, profile_error, adults_only, rate_preference):
    category = row["code"]
    first, last = date.fromisoformat(evidence["arrival"]), date.fromisoformat(evidence["departure"])
    nights = (last-first).days
    package=quote_policy.describe(publication.config.get("policy") if publication else None,
                                  evidence["arrival"],evidence["departure"],
                                  local=evidence["source"]=="local_demo")
    quote = {**package,"rate_preference":rate_preference,
             "category":category,"status":"unknown","reason":"no_source","source":"none",
             "currency":None,"nights":nights,"options":[],"profile_version":None,
             "checked_at":evidence["checked_at"],"valid_until":None}
    if evidence["status"] == "unknown":
        return quote
    if not row["available_units"] or evidence["status"] != "available":
        return {**quote,"status":"unavailable","reason":"not_available"}
    if evidence["source"] != "local_demo":
        return quote
    if adults_only is not True:
        return {**quote,"reason":"composition_unknown"}
    if not publication:
        return {**quote,"reason":profile_error or "profile_unavailable"}
    cfg = publication.config
    # The typed local inventory to profile catalog mapping is explicit; a category
    # added to inventory is not thereby entitled to an invented or borrowed price.
    label = CATEGORY_TERMS[category]
    fields = next((f for f in cfg["profile"]["fields"] if f["id"]=="category"),{})
    if label not in fields.get("values",[]):
        return {**quote,"reason":"unsupported_category"}
    facts={"check_in":first.isoformat(),"check_out":last.isoformat(),"rooms":1,
           "adults":evidence["guests"],"children_ages":"none","category":label}
    now=datetime.fromisoformat(evidence["checked_at"])
    try:
        local = now.astimezone(ZoneInfo(cfg["profile"]["timezone"]))
        rates,_ = sales.options(cfg, facts, [], local.date().isoformat())
    except (ValueError,TypeError,KeyError,OverflowError):
        return {**quote,"reason":"rate_unavailable"}
    if rate_preference=="standard" and package["package_policy"]=="mandatory":
        return {**quote,"reason":"mandatory_package"}
    regular=set(cfg["policy"]["regular_rates"])
    options=[]
    for key,rate in sorted(rates.items(),key=lambda r:(Decimal(r[1]["total"]),r[0])):
        if rate_preference=="standard" and key not in regular:
            continue
        calc=sales.basis(cfg,key,facts)
        amount=Decimal(rate["total"])
        if amount <= 0 or Decimal(calc["amount"])*calc["quantity"] != amount:
            continue  # never present an incomplete or internally inconsistent calculation
        public_rule=next((rule for rule in cfg["policy"]["campaigns"]
                          if key in rule["rates"] and not rule["entitlement"]),None)
        options.append({"rate_id":key,"rate_kind":"standard" if key in regular else "package",
                        "label":rate["label"],"terms":rate["terms"],
                        "total":format(amount,".2f"),"currency":cfg["profile"]["currency"],
                        "basis":"nightly" if calc["unit"]=="night" else "package",
                        "nightly_amount":calc["amount"] if calc["unit"]=="night" else None,
                        "night_count":nights,"campaign":public_rule["id"] if public_rule else None})
    if not options:
        return {**quote,"reason":"rate_unavailable"}
    midnight=local.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
    # The next policy date may change sale eligibility before the UI's 5-min window.
    valid=min(now+PRICE_TTL,midnight)
    # Report publication number and explicit pricing freshness; never issue an Offer/hold.
    return {**quote,"status":"priced","reason":"priced","source":"local_demo",
            "currency":"KGS","options":options[:MAX_OPTIONS],"options_truncated":len(options)>MAX_OPTIONS,
            "profile_version":publication.number,"valid_until":valid.isoformat()}


def _row_quotes(evidence, category, profile, profile_error, adults_only, rate_preference):
    rows=evidence["categories"]
    if not rows and category:
        # The UI and assistant can distinguish no trustworthy result from zero stock.
        rows=[{"code":category,"available_units":0}]
    return [_price(r,evidence,profile,profile_error,adults_only,rate_preference) for r in rows]


def evaluate(tenant, *, arrival, departure, guests, category=None,
             adults_only=False, nearby=False, version=None, rate_preference='any'):
    """One exact stay, at most one unfiltered alternate category read and six shifts.

    `nearby` is an explicit preference; the server never shortens a stay, drops a
    guest, or changes its category silently. Each returned alternative carries the
    source/time of its own verification; alternatives are suggestions, not holds.
    """
    if type(adults_only) is not bool or type(nearby) is not bool:
        raise ValueError("option_flags")
    if rate_preference not in ("any","standard"):
        raise ValueError("rate_preference")
    exact=inventory.lookup(tenant,arrival=arrival,departure=departure,guests=guests,category=category)
    profile, error=(_profile(tenant,version) if exact["source"]=="local_demo"
                    else (None,"no_source"))
    quotes=_row_quotes(exact,category,profile,error,adults_only,rate_preference)
    policy=quote_policy.describe(profile.config.get('policy') if profile else None,exact['arrival'],exact['departure'],local=exact['source']=='local_demo')
    result={**exact,**policy,"rate_preference":rate_preference,"price_scope":"local_demo" if exact["source"]=="local_demo" else "none",
            "quotes":quotes,"alternatives":[]}
    if exact["status"]!="unavailable":
        # A missing/stale source does not authorize speculative alternatives.
        return result
    alternatives=result["alternatives"]
    seen=set()

    def add(check,kind):
        if check["status"]!="available" or check["source"]!=exact["source"]:
            return
        for row in check["categories"]:
            key=(row["code"],check["arrival"],check["departure"])
            if (not row["available_units"] or key in seen or len(alternatives)>=MAX_ALTERNATIVES or
                    kind=="category" and row["code"]==category):
                continue
            seen.add(key)
            alt={k:check[k] for k in ("arrival","departure","guests","source","checked_at")}
            alt.update(kind=kind,category=row["code"],label=row["label"],
                       available_units=row["available_units"],quote=_price(row,check,profile,error,adults_only,rate_preference))
            if check.get("data_as_of"):
                alt["data_as_of"]=check["data_as_of"]
            alternatives.append(alt)

    if category is not None:
        other=inventory.lookup(tenant,arrival=exact["arrival"],departure=exact["departure"],guests=guests)
        add(other,"category")
    if nearby:
        first,last=map(date.fromisoformat,(exact["arrival"],exact["departure"]))
        for delta in (-1,1,-2,2,-3,3):
            if len(alternatives)>=MAX_ALTERNATIVES:
                break
            try:
                shifted_start,shifted_end=first+timedelta(days=delta),last+timedelta(days=delta)
            except OverflowError:
                continue
            shifted=inventory.lookup(tenant,arrival=shifted_start,departure=shifted_end,
                                     guests=guests,category=category)
            add(shifted,"dates")
    return result
