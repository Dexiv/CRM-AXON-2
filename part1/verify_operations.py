"""Real disposable PG readiness/operations/restore, no external transport.

Do not run against a deployed database. Temporary source and restore cluster
only; test changes to migration/grants/roles are restored immediately.
"""
import json
import os
import secrets
import tempfile
from datetime import timedelta
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

import stand
from tools import local

SENTINEL="SYNTHETIC-OPS-PRIVATE-NEVER-RETURN"


def verify(owner,pin):
    from django.test import Client
    from django.utils import timezone
    from axon.models import (Audit,Organization,Profile,Customer,Conversation,Case,Channel,ChannelThread,
                             ChannelInput,ChannelDelivery,Message,Offer,Operation,Outbox)
    from verify_holiday_policy import scope
    import operations_status as ops_status
    import runtime_health
    import ops
    now=timezone.now()
    def probe(status=200,client=None):
        c=client or Client(HTTP_HOST="127.0.0.1")
        r=c.get("/_health/ready")
        assert r.status_code==status,(r.status_code,r.content)
        assert r.json()=={"status":"ready" if status==200 else "not_ready"}
        assert r["Cache-Control"]=="no-store"
        return c

    c=probe()
    assert c.get("/_health/live").json()=={"status":"live"}
    expected=runtime_health.required_migrations()
    assert ("axon","0024_inventory_replacement") in expected
    assert any(app=="auth" for app,_ in expected) and any(app=="sessions" for app,_ in expected)
    # Removing only a non-leaf record while the final migration remains is
    # sufficient to reject readiness; no schema DDL and no live data.
    with local.connect(owner) as db:
        missing=db.execute("DELETE FROM django_migrations WHERE app='axon' AND name='0001_initial' RETURNING id,app,name,applied").fetchone()
        try:probe(503)
        finally:db.execute("INSERT INTO django_migrations(id,app,name,applied) VALUES (%s,%s,%s,%s)",missing)
        db.execute("REVOKE SELECT ON axon_profile FROM axon_runtime")
        try:probe(503)
        finally:db.execute("GRANT SELECT ON axon_profile TO axon_runtime")
        db.execute("ALTER TABLE axon_customer DISABLE ROW LEVEL SECURITY")
        try:probe(503)
        finally:db.execute("ALTER TABLE axon_customer ENABLE ROW LEVEL SECURITY")
        db.execute("ALTER ROLE axon_runtime BYPASSRLS")
        try:probe(503)
        finally:db.execute("ALTER ROLE axon_runtime NOBYPASSRLS")
        db.execute("CREATE ROLE qa_bypass NOLOGIN BYPASSRLS")
        db.execute("GRANT qa_bypass TO axon_runtime")
        try:probe(503)
        finally:
            db.execute("REVOKE qa_bypass FROM axon_runtime")
            db.execute("DROP ROLE qa_bypass")
        with db.transaction():
            db.execute("LOCK TABLE django_migrations IN ACCESS EXCLUSIVE MODE")
            started=monotonic()
            probe(503)
            blocked_seconds=monotonic()-started
            assert blocked_seconds<6,blocked_seconds
            assert c.get("/_health/live").json()=={"status":"live"}
    probe()

    # Synthetic in-flight state for diagnostics, not a supplier request.
    tenant=Organization.objects.get(slug="nomad-lab")
    other=Organization.objects.get(slug="steppe-hostel")
    with scope(tenant):
        profile=Profile.objects.select_related("active").get(tenant=tenant,code="hotel")
        customer=Customer.objects.create(tenant=tenant,name=SENTINEL,contacts={"contact":SENTINEL})
        chat=Conversation.objects.create(tenant=tenant,customer=customer,version=profile.active,
                                         pending_input=uuid4(),pending_since=now-timedelta(seconds=61))
        case=Case.objects.create(tenant=tenant,conversation=chat)
        channel=Channel.objects.create(tenant=tenant,provider="telegram",account=SENTINEL,profile=profile,enabled=True)
        thread=ChannelThread.objects.create(tenant=tenant,channel=channel,conversation=chat,sender=SENTINEL)
        for ix,state in enumerate(["queued","queued","queued","processing","review"]):
            # Set the fixture clock at insert; never rewrite immutable intake history.
            with patch.object(timezone,"now",return_value=now-timedelta(seconds=100+ix)):
                ChannelInput.objects.create(tenant=tenant,channel=channel,external_id=str(uuid4()),
                    sender=SENTINEL,body=SENTINEL,kind="message",state=state,
                    thread=thread if state in ("processing","review") else None,case=case if state=="processing" else None)
        for ix,state in enumerate(("sending","unknown")):
            message=Message.objects.create(tenant=tenant,conversation=chat,seq=ix+1,event_id=str(uuid4()),
                                           author="assistant",body=SENTINEL)
            with patch.object(timezone,"now",return_value=now-timedelta(seconds=121)):
                ChannelDelivery.objects.create(tenant=tenant,thread=thread,conversation=chat,message=message,state=state)
        waiting=Conversation.objects.create(tenant=tenant,customer=customer,version=profile.active,mode="waiting")
        offer=Offer.objects.create(tenant=tenant,case=case,evidence={},total=0,currency="KGS",
                                   expires_at=now+timedelta(minutes=30))
        reserve=Operation.objects.create(tenant=tenant,case=case,offer=offer,kind="reserve",state="unknown",
                                         action_key=str(uuid4()))
        Audit.objects.create(tenant=tenant,topic="model.usage",payload={"outcome":SENTINEL,
            "elapsed_ms":SENTINEL,"calls":[{"model":SENTINEL,"input_tokens":SENTINEL},SENTINEL]})
        Audit.objects.create(tenant=tenant,topic="case.command",payload={"handoff_reason":SENTINEL,
            "interpretation":{"intent":SENTINEL,"usage":{"checks":[{"code":SENTINEL}]}}})
        Audit.objects.create(tenant=tenant,topic="model.usage",payload={"outcome":"provider_error","elapsed_ms":27,
            "calls":[{"model":"synthetic-config","input_tokens":12,"output_tokens":3}]})
    with scope(other):
        Audit.objects.create(tenant=other,topic="model.usage",payload={"outcome":"completed","elapsed_ms":99,"calls":[]})
    base="/api/nomad-lab/part1/operations"
    anon=Client(HTTP_HOST="127.0.0.1")
    assert anon.get(base).status_code==403
    def signed(name):
        a=Client(HTTP_HOST="127.0.0.1")
        response=a.post("/api/login",{"username":name,"password":pin},content_type="application/json")
        assert response.status_code==200,response.status_code
        return a
    staff=signed("demo")
    employee=signed("employee")
    foreign=signed("admin2")
    assert employee.get(base).status_code==403 and foreign.get(base).status_code==403
    assert staff.get(base,HTTP_X_CHAT_TOKEN="synthetic").status_code==403
    assert staff.post(base,{},content_type="application/json").status_code==405
    assert staff.get(base,{"extra":"1"}).status_code==400
    def read():
        result=staff.get(base);assert result.status_code==200,result.status_code
        body=result.json()
        assert SENTINEL not in json.dumps(body,ensure_ascii=False)
        assert str(chat.pk) not in json.dumps(body)
        assert str(channel.pk) not in json.dumps(body)
        return body
    with scope(tenant):
        before=[m.objects.filter(tenant=tenant).count() for m in (Audit,ChannelInput,ChannelDelivery,Operation,Outbox)]
    with patch.dict(os.environ,{"LAB_NO_INTEGRATIONS":"1"}):
        started=monotonic(); data=read();elapsed_ms=(monotonic()-started)*1000
        assert data["status"]=="degraded",data["status"]
        assert data["provider"]["state"]=="offline"
        assert data["workers"]["states"]["not_started"]==1
        q=data["queues"]
        assert q["pending_model_turns"]["stale"]==1
        assert q["input_processing"]["stale"]==1
        assert q["input_queued"]["count"]==3 and q["input_review"]["count"]==1
        assert q["delivery_sending"]["stale"]==1 and q["delivery_unknown"]["count"]==1
        assert q["reservation_unknown"]["count"]==1
        assert q["waiting_conversations"]["count"]==1 and q["waiting_conversations"]["oldest_age_s"] is None
        assert set(("recover_pending","inspect_intake_worker","reconcile_delivery","reconcile_reservation",
                    "review_inputs","assign_dialogues","review_diagnostics"))<=set(data["actions"])
        assert data["model_evidence"]["sample"]["invalid"]>=1
        assert data["model_evidence"]["remote"]["turns"]==2
        assert data["model_evidence"]["remote"]["p95_turn_ms"]==27
        with patch.object(ops_status,"ROW_CAP",2):
            bounded=read()["queues"]["input_queued"]
            assert bounded["count"]==2 and bounded["at_least"],bounded
        with patch.object(ops_status.Budget,"check",side_effect=ops_status.SnapshotTimeout):
            bad=read()
            assert bad["status"]=="unavailable" and bad["queues"] is None
    with scope(tenant):
        after=[m.objects.filter(tenant=tenant).count() for m in (Audit,ChannelInput,ChannelDelivery,Operation,Outbox)]
    assert before==after
    # Verify new redacted API also guarded the pre-existing diagnostics route.
    legacy="/api/nomad-lab/diagnostics"
    assert staff.get(legacy,HTTP_X_CHAT_TOKEN="synthetic").status_code==403
    assert anon.get(legacy).status_code==403 and employee.get(legacy).status_code==403 and foreign.get(legacy).status_code==403
    raw=staff.get(legacy).json()
    assert SENTINEL not in json.dumps(raw) and set(raw["remote"]["models"])<={"configured","other"}
    print(f"PASS OPS: {len(expected)} required migrations, old record missing/unsafe role membership/BYPASSRLS/SELECT/RLS all 503; "
          f"locked migration probe {blocked_seconds:.3f}s, liveness intact; admin snapshot {elapsed_ms:.2f}ms, "
          "bounded stale evidence, no raw identifiers, malformed logs safe, 403 role/tenant, GET writes none.",flush=True)
    # Existing restore rehearsal now also compares complete table contents and
    # actual policy predicates/trigger definitions. Its rows are synthetic.
    with tempfile.TemporaryDirectory(prefix="axon-ops-stage8-restore-") as folder:
        restored=ops.restore_check(owner,folder)
    assert restored["counts_equal"] and restored["digests_equal"] and restored["report_equal"] and restored["content_equal"],{k:restored[k] for k in ("counts_equal","digests_equal","report_equal","report_differences","content_equal")}
    assert not restored["runtime_problems"] and restored["terminal_guard_verified"]
    print(f"PASS RESTORE: {restored['content_tables']} tables full row parity, {restored['dump_bytes']} bytes, "
          f"dump {restored['dump_s']}s restore {restored['restore_s']}s, restricted role isolation.",flush=True)


if __name__=="__main__":
    from django.db import connections
    pin=secrets.token_urlsafe(12)
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,pin)
        try:verify(owner,pin)
        finally:connections.close_all()
