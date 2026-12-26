"""Source-bound policy and capacity checks for the local Nomad case study.

The historic generic price fixture remains unchanged. A published exclusive demo
rule says NOT that a real Nomad Camp package is mandatory, only that the synthetic
configured example restricts that stay. Real package policy is unverified.
"""
import os

from . import campaigns, inventory


TERMS={"standard_twin":"Twin","standard_double":"Double","comfort":"Comfort","family":"Family"}
CODES={label:code for code,label in TERMS.items()}


def describe(policy,arrival,departure,*,local=False):
    unknown={"package_policy":"unknown","package_source":"none","package_reason":"not_verified"}
    if not local or policy is None:
        return unknown
    try:
        campaigns.validate(policy)
        a=inventory._date(arrival).isoformat()
        b=inventory._date(departure).isoformat()
        if a>=b:
            return unknown
    except (ValueError,KeyError,TypeError):
        return unknown
    exclusive=any(rule["enabled"] and rule["mode"]=="exclusive" and a<rule["until"] and rule["from"]<b
                  for rule in policy["campaigns"])
    return {"package_policy":"mandatory" if exclusive else "optional","package_source":"local_demo",
            "package_reason":"exclusive_fixture" if exclusive else "regular_permitted"}


def local_scope(tenant,*,force=False):
    # Only the interactive Nomad exercise opts in; generic historical workflow
    # and A/B fixtures keep their original independent pricing contracts.
    mode=force or os.getenv("LAB_WEB_ONLY")=="1" or os.getenv("LAB_NO_INTEGRATIONS")=="1"
    return bool(mode and inventory._fixture(tenant))


def party(facts):
    count=facts.get("adults")
    kids=facts.get("children_ages")
    if type(count) is not int or count<1 or not isinstance(kids,str):
        return None
    if kids not in ("none",""):
        try:
            ages=[int(n) for n in kids.split(",")]
        except ValueError:
            return None
        if any(n<0 or n>17 for n in ages):
            return None
        count+=len(ages)
    return count


def local_read(tenant,facts,*,force=False):
    """A verified one-room local availability read; no reservation or price here."""
    if not local_scope(tenant,force=force):
        return {"status":"unknown","reason":"no_source","categories":[]} if force else None
    guests=party(facts)
    label=facts.get("category")
    category=CODES.get(label) if isinstance(label,str) else None
    if label is not None and category is None:
        return {"status":"unknown","reason":"no_source","categories":[]}
    if guests is None or guests>8 or facts.get("rooms")!=1:
        return {"status":"unknown","reason":"unsupported_party","categories":[]}
    try:
        return inventory.lookup(tenant,arrival=facts["check_in"],departure=facts["check_out"],
                                guests=guests,category=category)
    except (ValueError,KeyError,TypeError):
        return {"status":"unknown","reason":"no_source","categories":[]}


def guard_rates(tenant,config,facts,grants,today,pricing,*,evidence=None,force=False):
    """Availability filters only the configured, authoritative local rate IDs."""
    if config["profile"].get("adapter")!="exely":
        return pricing(config,facts,grants,today)
    checked=local_read(tenant,facts,force=force) if evidence is None else evidence
    if checked is None:
        return pricing(config,facts,grants,today)
    if checked["status"]=="unknown":
        return {},"source_unavailable"
    if checked["status"]=="unavailable":
        return {},("capacity_mismatch" if checked["reason"]=="capacity" else "stay_unavailable")
    rates,reason=pricing(config,facts,grants,today)
    if not rates:
        return rates,reason
    categories={TERMS[row["code"]] for row in checked["categories"] if row["code"] in TERMS and row["available_units"]>0}
    matching={key:row for key,row in rates.items() if config["catalog"][key]["category"] in categories}
    return (matching,reason) if matching else ({},"stay_unavailable")


def public_evidence(tenant,config,facts,*,evidence=None):
    """Only structured public fields; do not disclose internal eligibility evidence."""
    if config["profile"].get("adapter")!="exely" or not local_scope(tenant):
        return {}
    checked=local_read(tenant,facts) if evidence is None else evidence
    result=describe(config.get("policy"),facts.get("check_in"),facts.get("check_out"),
                    local=bool(checked and checked.get("source")=="local_demo"))
    if checked and checked.get("reason")=="capacity":
        rows=checked["categories"]
        guests=party(facts)
        result.update(guests=guests,capacity_max=max((r["capacity"] for r in rows),default=0),
                      requested_category=CODES.get(facts.get("category")))
        same=inventory.lookup(tenant,arrival=facts["check_in"],departure=facts["check_out"],guests=guests)
        result["same_stay_alternatives"]=[
            {**row,"arrival":same["arrival"],"departure":same["departure"],"guests":guests,
             "source":"local_demo","checked_at":same["checked_at"]}
            for row in same["categories"] if same["source"]=="local_demo" and same["status"]=="available"
            and row["available_units"]>0 and row["capacity"]>=guests and row["code"]!=result["requested_category"]
        ][:4]
    return result


def standard_preference(tenant,case):
    """Trusted server-side preference, not a quote form field or model suggestion."""
    if not inventory._fixture(tenant):
        return False
    pref=case.focus.get("stay_rate_preference")
    if isinstance(pref,dict) and pref.get("value")=="standard":
        return True
    # Compatibility with the previous short-lived read-only conversation slot.
    ctx=case.focus.get("inventory_question")
    return bool(isinstance(ctx,dict) and isinstance(ctx.get("slots"),dict)
                and ctx["slots"].get("_rate")=="standard")


def regular_only(config,rates,reason,facts):
    """A preference may narrow eligible rates; it can never widen policy."""
    if not rates:
        return rates,reason
    regular=set(config["policy"]["regular_rates"])
    selected={key:item for key,item in rates.items() if key in regular}
    if selected:
        return selected,reason
    policy=describe(config["policy"],facts["check_in"],facts["check_out"],local=True)
    return {},("mandatory_package" if policy["package_policy"]=="mandatory" else "standard_rate_unavailable")
