"""Bounded, read-only operations snapshot for a tenant administrator.

Counts are evidence from existing state, not connectivity probes, booking
actions or proof of production availability. No ids, texts, addresses, raw
provider responses or credential values are emitted.
"""
from datetime import datetime
from time import monotonic

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError,connection,transaction
from django.utils import timezone
from axon import diagnostics,views
from axon.models import Channel,ChannelInput,ChannelDelivery,Conversation,Operation,Outbox
from channel_loop import tenant_observation
from runtime_health import required_migrations
from stand_channels import model_capability,model_observations

ROW_CAP=500
CHANNEL_CAP=100
AUDIT_CAP=200
QUERY_TOTAL_MS=3000
QUERY_MAX_MS=1100
TURN_STALE_SECONDS=60
INPUT_STALE_SECONDS=90
DELIVERY_STALE_SECONDS=120
RESERVE_STALE_SECONDS=900
QUEUE_ADVISORY_SECONDS=300
OBSERVATION_STALE_SECONDS=300


class SnapshotTimeout(Exception):
    pass


class Budget:
    """Shared wall-clock allowance plus a per-statement PostgreSQL timeout.
    A partial query set becomes unavailable, never a misleading zero report."""
    def __init__(self):
        self.until=monotonic()+QUERY_TOTAL_MS/1000

    def check(self):
        remaining=int((self.until-monotonic())*1000)
        if remaining<=0:
            raise SnapshotTimeout
        with connection.cursor() as cur:
            cur.execute("SELECT set_config('statement_timeout',%s,true)",[str(min(remaining,QUERY_MAX_MS))+"ms"])
        if monotonic()>=self.until:
            raise SnapshotTimeout


def sample_ages(values,now,threshold=None,*,cap=ROW_CAP):
    """Everything beyond cap is a lower bound. Age at observed DB timestamp;
    absent/untrusted timestamps are explicitly unknown."""
    capped=len(values)>cap
    observed=values[:cap]
    ages=[]
    for value in observed:
        if isinstance(value,datetime) and value.tzinfo is not None:
            seconds=(now-value).total_seconds()
            if seconds>=-5:
                ages.append(max(0,int(seconds)))
    reliable=len(observed)==len(ages)
    return {"count":len(observed),"at_least":capped,
            "oldest_age_s":max(ages) if reliable and ages else None,
            "stale":sum(a>=threshold for a in ages) if threshold is not None and reliable else None,
            "stale_after_s":threshold}


def _age_rows(q,field,now,budget,threshold=None):
    budget.check()
    times=list(q.order_by(field,"pk").values_list(field,flat=True)[:ROW_CAP+1])
    return sample_ages(times,now,threshold,cap=ROW_CAP)


def queues(tenant,now,budget):
    inputs=ChannelInput.objects.filter(tenant=tenant,public=False,group_head__isnull=True)
    sends=ChannelDelivery.objects.filter(tenant=tenant)
    chats=Conversation.objects.filter(tenant=tenant)
    # ChannelThread is optional (web chat). Closed channels do not constitute
    # waiting work; timestamp of handoff is not maintained on Conversation,
    # so don't assert a wait SLA from conversation.created_at.
    waiting=chats.filter(
                mode="waiting",channel_thread__closed_at__isnull=True)
    reserve=Operation.objects.filter(tenant=tenant,kind="reserve")
    result={
        "pending_model_turns":_age_rows(chats.filter(pending_input__isnull=False),"pending_since",now,budget,TURN_STALE_SECONDS),
        "input_queued":_age_rows(inputs.filter(state="queued"),"created_at",now,budget),
        "input_processing":_age_rows(inputs.filter(state="processing"),"updated_at",now,budget,INPUT_STALE_SECONDS),
        "input_review":_age_rows(inputs.filter(state="review"),"created_at",now,budget),
        "delivery_queued":_age_rows(sends.filter(state="queued"),"created_at",now,budget),
        "delivery_sending":_age_rows(sends.filter(state="sending"),"updated_at",now,budget,DELIVERY_STALE_SECONDS),
        "delivery_unknown":_age_rows(sends.filter(state="unknown"),"updated_at",now,budget),
        "reservation_pending":_age_rows(reserve.filter(state="pending"),"created_at",now,budget,RESERVE_STALE_SECONDS),
        "reservation_unknown":_age_rows(reserve.filter(state="unknown"),"created_at",now,budget),
        "event_outbox_queued":_age_rows(Outbox.objects.filter(tenant=tenant,state="queued"),"created_at",now,budget),
    }
    budget.check()
    # Read a constant instead of contact/identifier columns.
    from django.db.models import Value
    markers=list(waiting.order_by("pk").values_list(Value(1),flat=True)[:ROW_CAP+1])
    result["waiting_conversations"]={"count":min(len(markers),ROW_CAP),"at_least":len(markers)>ROW_CAP,
                                    "oldest_age_s":None,"stale":None,"stale_after_s":None}
    return result


def provider_state(capability,observations,latest,now):
    kind=capability.get("provider")
    if kind=="offline":
        return {"state":"offline","kind":None,"observation":None,"evidence_age_s":None,"evidence_source":"none"}
    if kind!="configured":
        return {"state":"not_configured","kind":None,"observation":None,"evidence_age_s":None,"evidence_source":"none"}
    provider=capability.get("providerName")
    provider=provider if provider in ("gemini","openrouter") else "configured"
    last=(observations or {}).get("last")
    evidence=last or latest
    stamp=evidence.get("at") if evidence else None
    if type(stamp) is str:
        try:stamp=datetime.fromisoformat(stamp)
        except (ValueError,OverflowError):stamp=None
    age=None
    if isinstance(stamp,datetime) and stamp.tzinfo is not None:
        seconds=(now-stamp).total_seconds()
        if seconds>=-5:age=max(0,int(seconds))
    outcome=evidence.get("outcome") if evidence else None
    good=outcome in ("completed","interpreted","accepted")
    failed=outcome in ("auth","model_not_found","quota","invalid_request","upstream","http_error","budget",
                        "unavailable","provider_unavailable","timeout","transport","failed","incomplete",
                        "provider_error","verification_failed","validation_exhausted","interpretation_timeout","turn_failed")
    state="configured_unobserved"
    if age is not None:
        state="stale_evidence" if age>OBSERVATION_STALE_SECONDS else "observed_failure" if failed else "observed_outcome" if good else "observed_other"
    return {"state":state,"kind":provider,"observation":observations,"evidence_age_s":age,
            "evidence_source":"stand_adapter" if last else "tenant_audit" if latest else "none"}


def build(tenant):
    now=timezone.now();budget=Budget()
    budget.check()
    evidence=diagnostics.report(tenant,AUDIT_CAP)
    pending=queues(tenant,now,budget)
    budget.check()
    channels=list(Channel.objects.filter(tenant=tenant).order_by("pk").values("id","enabled")[:CHANNEL_CAP+1])
    local=bool(settings.LOCAL)
    workers=tenant_observation(tenant,channels[:CHANNEL_CAP],local=local)
    remote=evidence["remote"]
    provider=provider_state(model_capability(tenant),model_observations(tenant),remote.get("latest"),now)
    actions=[]
    degraded=False
    if pending["pending_model_turns"]["stale"]:
        actions.append("recover_pending");degraded=True
    if pending["input_processing"]["stale"]:
        actions.append("inspect_intake_worker");degraded=True
    if pending["delivery_sending"]["stale"] or pending["delivery_unknown"]["count"]:
        actions.append("reconcile_delivery");degraded=True
    if pending["reservation_pending"]["stale"] or pending["reservation_unknown"]["count"]:
        actions.append("reconcile_reservation");degraded=True
    if workers["stopped"] or workers["degraded"] or workers["stale"]:
        actions.append("inspect_worker");degraded=True
    if provider["state"]=="observed_failure":
        actions.append("inspect_provider");degraded=True
    elif provider["state"]=="not_configured":
        actions.append("configure_provider")
    if pending["input_review"]["count"]:
        actions.append("review_inputs")
    if pending["waiting_conversations"]["count"]:
        actions.append("assign_dialogues")
    if any((pending[k]["oldest_age_s"] or 0)>QUEUE_ADVISORY_SECONDS for k in ("input_queued","delivery_queued")):
        actions.append("inspect_queue")
    if evidence["sample"]["invalid"]:
        actions.append("review_diagnostics")
    if len(channels)>CHANNEL_CAP or any(v["at_least"] for v in pending.values()):
        actions.append("bounded_snapshot")
    status="degraded" if degraded else "attention" if actions else "unobserved" if (
        workers["unobserved"] or provider["state"] in ("configured_unobserved","stale_evidence")) else "observed"
    leaf=max((name for app,name in required_migrations() if app=="axon"),default=None)
    return {"version":1,"status":status,"checked_at":now.isoformat(),
            "source":"local_stand" if local else "server",
            "migration":leaf,"provider":provider,
            "workers":{"scope":"stand_process" if local else "external_workers_unobserved",
                       "sample_count":min(len(channels),CHANNEL_CAP),"at_least":len(channels)>CHANNEL_CAP,
                       "states":workers,"loop_stale_s":90,"poll_stale_s":360},
            "queues":pending,"model_evidence":evidence,"actions":actions,
            "limits":{"queue_rows":ROW_CAP,"audit_events":AUDIT_CAP,"channels":CHANNEL_CAP,
                      "queued_advisory_s":QUEUE_ADVISORY_SECONDS}}


@views.endpoint("GET")
def status(request,data,tenant):
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    views.member(request,tenant,admin=True)
    if request.GET:
        raise ValueError("operations_query")
    try:
        # On timeout roll back the inner savepoint before returning an explicit
        # unavailable snapshot; never report a mixture of stale and zero data.
        with transaction.atomic(),connection.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout='800ms'")
            return build(tenant)
    except (DatabaseError,SnapshotTimeout):
        return {"version":1,"status":"unavailable","checked_at":timezone.now().isoformat(),
                "provider":None,"workers":None,"queues":None,"model_evidence":None,
                "actions":["retry_diagnostics"]}
