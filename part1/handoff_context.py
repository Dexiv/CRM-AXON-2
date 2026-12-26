"""Staff-only, case-scoped handoff view. A snapshot is not a reservation.

The conversation history, staff intake and core deal stay authoritative. This
read-only projection exposes only allowlisted stay facts and evidence from the
same case. No text from model requests, raw provider exceptions, identities,
contacts, booking receipts, arbitrary audit payloads or external calls.
"""
from datetime import date,datetime,timedelta
from uuid import UUID
import re

CATEGORIES={"standard_twin":"Standard Twin","standard_double":"Standard Double","comfort":"Comfort","family":"Family"}
CORE_LABELS={"standard_twin":"Twin","standard_double":"Double","comfort":"Comfort","family":"Family"}
PUBLIC_FIELDS=("check_in","check_out","rooms","adults","children_ages","guest_count","category")
REASONS={
    "guest":"guest_requested","inventory_needs_staff":"inventory_review",
    "inventory_delivery_stale":"stale_delivery","provider_error":"assistant_unverified",
    "verification_failed":"assistant_unverified","invalid_response":"assistant_unverified",
    "model_disabled":"assistant_unavailable","interpretation_timeout":"assistant_unverified",
    "model_handoff":"assistant_review","profile_review":"assistant_review",
    "needs_secure_form":"secure_form","conversation_handoff":"conversation_handoff",
    "sales_request":"sales_request","staff_intake":"staff_intake",
}
DECISIONS=("available","unavailable","unknown","clarify","handoff")


def _date(value):
    if not isinstance(value,str) or len(value)!=10:
        return None
    try:
        result=date.fromisoformat(value)
        return result if result.isoformat()==value else None
    except ValueError:
        return None


def _stamp(value):
    if not isinstance(value,str):
        return None
    try:
        d=datetime.fromisoformat(value.replace("Z","+00:00"))
        return d if d.tzinfo else None
    except (ValueError,OverflowError):
        return None


def _uuid(value):
    if not isinstance(value,str):
        return None
    try:
        return value if str(UUID(value))==value else None
    except ValueError:
        return None


def _int(value,low,high):
    return type(value) is int and low<=value<=high


def stay(value):
    """Guest slots from a validated concierge turn, never arbitrary metadata."""
    if not isinstance(value,dict):
        return {}
    out={}
    for k in ("arrival","departure"):
        if _date(value.get(k)):
            out[k]=value[k]
    if "arrival" in out and "departure" in out and not 1<=(_date(out["departure"])-_date(out["arrival"])).days<=30:
        out.pop("arrival");out.pop("departure")
    if _int(value.get("guests"),1,8):
        out["guests"]=value["guests"]
    category=value.get("category")
    if isinstance(category,str) and category in CATEGORIES:
        out["category"]=category
    return out


def party_fields(profile, facts):
    """Public, profile-valid hotel fields only; exclude custom/private/contact."""
    from architecture.profiles.validator import valid_value
    from axon.core.instructions import public_field
    specs={f["id"]:f for f in profile.get("fields",[]) if f.get("id") in PUBLIC_FIELDS
           and public_field(f,profile.get("private",()))}
    out={}
    for key in PUBLIC_FIELDS:
        value=facts.get(key)
        if key not in specs or not valid_value(specs[key],value):
            continue
        if key in ("check_in","check_out") and not _date(value):
            continue
        if key in ("rooms","adults","guest_count") and not _int(value,1,20):
            continue
        if key=="category" and (not isinstance(value,str) or value not in CORE_LABELS.values()):
            continue
        if key=="children_ages" and (type(value) is not str or not (
            value=="none" or re.fullmatch(r"(?:[0-9]|1[0-7])(?:,(?:[0-9]|1[0-7])){0,7}",value))):
            continue
        out[key]=value
    return out


def draft_fields(profile, requested, adults_only, *, complete):
    """Convert a typed one-room request to *draft inputs*, never a confirmed booking.

    Total guest count is not adult count unless explicitly asserted. Unknown
    children are not invented or silently omitted as a claim of no children.
    Unsupported categories remain visible in requested stay but not copied into
    a profile enum that doesn't allow them.
    """
    if not complete:
        return {}
    values={}
    for a,b in (("arrival","check_in"),("departure","check_out"),("guests","guest_count")):
        if a in requested:
            values[b]=requested[a]
    if all(k in requested for k in ("arrival","departure","guests")):
        values["rooms"]=1
    if adults_only and "guests" in requested:
        values.update(adults=requested["guests"],children_ages="none")
    if requested.get("category") in CORE_LABELS:
        values["category"]=CORE_LABELS[requested["category"]]
    return party_fields(profile,values)


def snapshot(note, *, at, now, superseded=False):
    """Normalize the latest evidence. 'fresh' means current timestamp only, not reservation."""
    if not isinstance(note,dict) or note.get("decision") not in DECISIONS:
        return None
    decision=note["decision"]
    details=note.get("details") if isinstance(note.get("details"),dict) else {}
    requested=stay(note.get("requested_stay") or details)
    source=details.get("source")
    if source not in ("local_demo","pms_snapshot"):
        source="none"
    checked=_stamp(details.get("checked_at"));as_of=_stamp(details.get("data_as_of"))
    if source=="local_demo" and not as_of:
        as_of=checked
    valid_scope=(all(k in requested for k in ("arrival","departure","guests")) and stay(details)==requested
                 and note.get("source")==source and note.get("checked_at")==details.get("checked_at"))
    rows=[]
    if valid_scope and decision in ("available","unavailable") and source!="none" and checked and as_of:
        cats=details.get("categories")
        if isinstance(cats,list) and 1<=len(cats)<=4:
            seen=set()
            for r in cats:
                if not isinstance(r,dict):
                    rows=[];break
                code=r.get("code");cap=r.get("capacity");units=r.get("available_units")
                if (not isinstance(code,str) or code not in CATEGORIES or code in seen
                        or requested.get("category") and code!=requested["category"]
                        or not _int(cap,1,8) or not _int(units,0,100000) or units and cap<requested["guests"]):
                    rows=[];break
                seen.add(code);rows.append({"category":code,"capacity":cap,"available_units":units})
    verified=bool(rows) and (decision=="available")==any(r["available_units"] for r in rows) and (as_of-checked).total_seconds()<=30
    if not verified:
        source="none";rows=[];decision=decision if decision in ("clarify","handoff") else "unknown"
        checked=as_of=None
        state="unverified"
    elif superseded:
        state="superseded"
    elif any(not -30<=(now-stamp).total_seconds()<=300 for stamp in (checked,as_of)):
        state="stale"
    else:
        state="fresh_snapshot"
    package="unknown"
    if source=="local_demo" and details.get("package_source")=="local_demo":
        raw=details.get("package_policy");why=details.get("package_reason")
        if (raw,why) in (("mandatory","exclusive_fixture"),("optional","regular_permitted")):
            package=raw
    constraint=("capacity" if rows and all(r["capacity"]<requested["guests"] for r in rows) else
                "no_units" if rows and not any(r["available_units"] for r in rows) else "none")
    raw_pref=note.get("rate_preference",details.get("rate_preference"))
    pref=raw_pref if raw_pref in ("standard","any") else None
    return {"decision":decision,"source":source,"state":state,"checked_at":checked.isoformat() if checked else None,
            "data_as_of":as_of.isoformat() if as_of else None,"recorded_at":at.isoformat(),
            "requested":requested,"adults_only":bool(note.get("adults_only",details.get("adults_only")) is True),
            "need":constraint,"categories":rows,"package_policy":package,"rate_preference":pref,
            "missing":[k for k in note.get("missing",[]) if isinstance(k,str) and k in ("arrival","departure","guests","category")]
                      if isinstance(note.get("missing"),list) else []}


def context(request,data,tenant,case_id):
    """GET /part1/cases/<uuid>/handoff-context, using endpoint's tenant transaction."""
    from django.core.exceptions import PermissionDenied
    from django.utils import timezone
    from architecture.profiles.validator import require
    from axon import views
    from axon.models import Audit,Message
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    actor=views.member(request,tenant)
    require(not request.GET,"query")
    # Queue-visible but unassigned cases do not authorize any context reads.
    case=views.accessible(tenant,actor).select_related("conversation__version__profile").get(pk=case_id)
    chat=case.conversation
    if chat.version.profile.code!="hotel":
        return {"applicable":False}
    records=Audit.objects.filter(tenant=tenant,topic="case.command",payload__case=str(case.pk))
    latest=records.filter(payload__availability__isnull=False).order_by("-created_at","-pk").first()
    handed=records.filter(payload__handoff_reason__isnull=False).order_by("-created_at","-pk").first()
    fields=party_fields(chat.version.config["profile"],case.fields)
    preference=case.focus.get("stay_rate_preference")
    durable=(isinstance(preference,dict) and preference.get("value")=="standard")
    reason=None
    if handed:
        raw_reason=handed.payload.get("handoff_reason")
        reason=REASONS.get(raw_reason,"staff_review") if isinstance(raw_reason,str) else "staff_review"
    # Exclude a pure handoff/take: these transfer the same request. New guest
    # messages or recalculation/acceptance after the snapshot supersede it.
    later=bool(latest and records.filter(created_at__gt=latest.created_at,
                                       payload__action__in=("message","quote","accept","staff_intake")).exists())
    current=snapshot(latest.payload.get("availability"),at=latest.created_at,now=timezone.now(),
                     superseded=later) if latest else None
    # An unknown/clarification turn must not copy older unverified or changed values.
    picked=(current or {}).get("requested") or {}
    if not picked and durable:
        picked=stay(preference.get("stay"))
    complete=bool(current and not later and current["decision"] in ("available","unavailable","unknown")
                  and all(k in picked for k in ("arrival","departure","guests")))
    draft=draft_fields(chat.version.config["profile"],picked,bool(current and current["adults_only"]),complete=complete)
    event=_uuid(latest.payload.get("event")) if latest else None
    msg_seq=Message.objects.filter(tenant=tenant,conversation=chat,case_number=case.number,
        event_id=event+"/client").values_list("seq",flat=True).first() if event else None
    # Recheck membership and ownership before returning a scoped result.
    views.accessible(tenant,views.member(request,tenant)).get(pk=case_id)
    visible=bool(current or durable or handed or chat.mode!="auto")
    return {"applicable":visible,"case_id":str(case.pk),"chat_id":str(chat.pk),"case_number":case.number,
            "mode":chat.mode,"fields":fields,"request":picked,"draft_fields":draft,
            "rate_preference":"standard" if durable else None,
            "preference_scope":stay(preference.get("stay")) if durable else {},
            "handoff_reason":reason,"handoff_at":handed.created_at.isoformat() if handed else None,
            "evidence":current,"event_ref":event,"message_seq":msg_seq}
