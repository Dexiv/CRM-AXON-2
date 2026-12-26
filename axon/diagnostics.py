"""Aggregate technical outcomes without serializing prompts, replies or contact details."""
from collections import Counter
from datetime import datetime
from math import ceil, isfinite
import os

from django.db import transaction

from .models import Audit


# These are application-owned classifications only, never arbitrary audit
# payload keys/prose. Unknown historical versions remain visible as "other".
REASONS=frozenset(("guest","human_requested","model_handoff","interpretation_timeout",
    "turn_failed","model_disabled","validation_exhausted","verification_failed","provider_error",
    "stage_handoff","staff_takeover","staff_intake","channel_review","manual","free_text",
    "case_scope_review","source_changed","previous_thread","attachment_review","ambiguous_reference",
    "topic_changed","out_of_order","unverified_reply","inventory_delivery_stale",
    "inventory_handoff","guest_handoff","staff_requested","no_profile","ambiguous","other"))
INTENTS=frozenset(("update","clarify","handoff","acknowledge","pause","scope_review",
                   "staff","consult","keep","accept_help","submit","other","unclassified"))
OUTCOMES=frozenset(("interpreted","completed","accepted","model_handoff","provider_error",
    "verification_failed","validation_exhausted","interpretation_timeout","turn_failed",
    "local_capacity","timeout","transport_failed","connect_failed","request_rejected",
    "response_rejected","output_limit","proposal_rejected","private_input","case_scope",
    "estimate_quantity","expired_help","invalid_reference","invalid_reading","disagreement",
    "address_uncertain","pause_conflict","unconfirmed_help","withdrawal_conflict","expired_context","other"))
CHECKS=frozenset(("local_capacity","connect_failed","timeout","transport_failed",
                   "request_rejected","response_rejected","output_limit","proposal_rejected"))
MAX_CALLS_PER_TURN=64
MAX_TOKENS_PER_CALL=10_000_000
MAX_ELAPSED_MS=300_000


def category(value,allowed,default="other"):
    return value if type(value) is str and value in allowed else default


def mapping(value):
    return value if type(value) is dict else {}


def timestamp(value):
    return value if isinstance(value,datetime) and value.tzinfo is not None else None


def handoff_cause(reason, interpretation):
    """Separate technical failures from routing decisions without guessing user intent."""
    reason=category(reason,REASONS)
    if reason in ("guest","human_requested"):
        return "explicit_request"
    if reason=="model_handoff":
        return "model_requested"
    if reason in ("interpretation_timeout","turn_failed","model_disabled","validation_exhausted"):
        return reason
    if reason in ("verification_failed","provider_error"):
        checks=mapping(mapping(interpretation).get("usage")).get("checks")
        if type(checks) is list:
            for check in reversed(checks[-MAX_CALLS_PER_TURN:]):
                code=mapping(check).get("code")
                if type(code) is str and code in CHECKS:
                    return code
        return reason
    return "other"


def resolve(pending, tenant):
    result = pending.resolve()
    if len(result) > 3 and result[3]["calls"]:
        # Record actual network attempts before applying the proposal. A concurrent
        # edit, timeout or human takeover may legitimately discard the entire turn.
        from .channels.http import scope
        with transaction.atomic():
            scoped = scope(tenant.slug)
            if scoped.pk != tenant.pk:
                raise ValueError("scope_changed")
            Audit.objects.create(tenant=scoped, topic="model.usage", payload={
                "turn": result[0], "provider": result[2], "outcome": result[1].reason,
                "elapsed_ms": result[3]["elapsed_ms"], "calls": result[3]["calls"],
                "checks": result[3].get("checks", [])})
    return result


def summarize(rows, limit, *, configured_model=""):
    """Bounded aggregate of audit rows. Invalid data cannot be serialized as
    metric keys, crash the report or turn missing measurements into zero."""
    handoffs, causes, intents, outcomes, models = (Counter() for _ in range(5))
    unsent=Counter()
    elapsed=[]
    total_calls=0
    token_totals={"input_tokens":0,"output_tokens":0}
    token_known={"input_tokens":True,"output_tokens":True}
    commands=knowledge=date_hints=invalid=turns=0
    latest=None
    for raw in rows[:limit]:
        row=mapping(raw)
        payload=mapping(row.get("payload"))
        malformed=type(row.get("payload")) is not dict
        if row.get("topic")=="model.usage":
            turns+=1
            reason=category(payload.get("outcome"),OUTCOMES)
            outcomes[reason]+=1
            if latest is None:
                latest={"outcome":reason,"at":timestamp(row.get("created_at"))}
            duration=payload.get("elapsed_ms")
            if type(duration) in (int,float) and 0<=duration<=MAX_ELAPSED_MS and isfinite(duration):
                elapsed.append(duration)
            else:
                malformed=True
            calls=payload.get("calls")
            if type(calls) is not list or not calls or len(calls)>MAX_CALLS_PER_TURN:
                malformed=True
                token_known={key:False for key in token_known}
                calls=calls[:MAX_CALLS_PER_TURN] if type(calls) is list else []
            for call in calls:
                if type(call) is not dict:
                    malformed=True
                    token_known={key:False for key in token_known}
                    continue
                total_calls+=1
                # No arbitrary model string ever leaves the audit. The bucket
                # only says whether it matches the current configuration.
                models["configured" if configured_model and call.get("model")==configured_model else "other"]+=1
                for key in token_totals:
                    val=call.get(key)
                    if type(val) is int and 0<=val<=MAX_TOKENS_PER_CALL:
                        token_totals[key]+=val
                    else:
                        token_known[key]=False
            invalid+=int(malformed)
            continue
        if row.get("topic")!="case.command":
            invalid+=1
            continue
        commands+=1
        if payload.get("handoff_reason"):
            reason=category(payload.get("handoff_reason"),REASONS)
            handoffs[reason]+=1
            causes[handoff_cause(reason,payload.get("interpretation"))]+=1
        if payload.get("interpretation"):
            interpretation=mapping(payload.get("interpretation"))
            malformed|=type(payload.get("interpretation")) is not dict
            if payload.get("delivery_failure")=="before_model_send":
                unsent[handoff_cause("provider_error",interpretation)]+=1
            else:
                intents[category(interpretation.get("intent","unclassified"),INTENTS)]+=1
        knowledge+=int("knowledge" in payload)
        date_hints+=int("date_hint" in payload)
        invalid+=int(malformed)
    elapsed.sort()

    def percentile(p):
        return elapsed[ceil(len(elapsed)*p)-1] if elapsed else None

    return {"sample":{"events":min(len(rows),limit),"truncated":len(rows)>limit,
                      "invalid":invalid,"newest":timestamp(mapping(rows[0]).get("created_at")) if rows else None,
                      "oldest":timestamp(mapping(rows[min(len(rows),limit)-1]).get("created_at")) if rows else None},
            "commands":commands,"interpretations":dict(intents),"handoff_causes":dict(causes),
            "unsent_messages":dict(unsent),"knowledge_answers":knowledge,"date_hints":date_hints,
            "handoffs":dict(handoffs),
            "remote":{"turns":turns,"calls":total_calls,"outcomes":dict(outcomes),"models":dict(models),
                      "timed_turns":len(elapsed),"latest":latest,
                      "partial":bool(invalid),
                      "p50_turn_ms":percentile(.5),"p95_turn_ms":percentile(.95),
                      **{key:token_totals[key] if total_calls and token_known[key] else None for key in token_totals},
                      "cost":None}}


def report(tenant,limit):
    # A bounded sample can cut through conversations; counts are not rates of
    # successful cases. Limit is also guarded here for non-HTTP callers.
    if type(limit) is not int or not 1<=limit<=2000:
        raise ValueError("diagnostics_limit")
    rows=list(Audit.objects.filter(tenant=tenant,topic__in=["case.command","model.usage"])
              .order_by("-created_at","-id").values("topic","created_at","payload")[:limit+1])
    return summarize(rows,limit,configured_model=os.getenv("AXON_OPENAI_MODEL",""))
