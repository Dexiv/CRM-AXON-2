"""Bounded local regression sample, NOT a production load test.

20 actual availability HTTP-view reads via four Django test-client threads, plus a
two-writer same-room race on one disposable PostgreSQL. No network provider, hotel
guest, payment or production instance. Latencies exclude cluster setup.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from time import perf_counter
from uuid import uuid4
import math
import secrets
import statistics
import stand
from tools import local
from verify_holiday_policy import scope

N=20
WORKERS=4

def verify():
    from django.db import connections
    from django.test import Client
    from django.utils import timezone
    from axon.models import Organization,Membership,InventoryHold,Submission
    from axon import inventory
    from axon.studio import Conflict
    tenant=Organization.objects.get(slug="nomad-lab")
    actor=Membership.objects.get(tenant=tenant,role="admin")
    day=timezone.localdate()
    a,b=(day+timedelta(days=10)).isoformat(),(day+timedelta(days=12)).isoformat()
    q={"arrival":a,"departure":b,"guests":2,"category":"comfort","adults_only":True}
    url="/api/nomad-lab/part1/availability/ask"
    with scope(tenant):before=(InventoryHold.objects.filter(tenant=tenant).count(),Submission.objects.filter(tenant=tenant).count())
    def read(i):
        try:
            client=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
            csrf=client.get("/api/csrf").json()["csrf"]
            start=perf_counter()
            result=client.post(url,{"profile":"hotel","language":"en","query":q},content_type="application/json",HTTP_X_CSRFTOKEN=csrf)
            ms=(perf_counter()-start)*1000
            assert result.status_code==200,result.status_code
            data=result.json()
            assert data["decision"]=="available" and data["source"]=="local_demo",data["decision"]
            return ms
        finally:connections.close_all()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        start=perf_counter(); values=sorted(pool.map(read,range(N)));wall=perf_counter()-start
    with scope(tenant):assert before==(InventoryHold.objects.filter(tenant=tenant).count(),Submission.objects.filter(tenant=tenant).count())
    barrier=Barrier(2)
    def claim(_i):
        try:
            barrier.wait(timeout=5)
            with scope(tenant):
                answer=inventory.change(tenant,actor,{"action":"hold","arrival":a,"departure":b,
                    "category":"comfort","guests":2,"request_id":str(uuid4())})
                return ("held",answer["hold"]["id"])
        except Conflict as e:return ("conflict",str(e))
        finally:connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool:outcomes=list(pool.map(claim,range(2)))
    assert sorted(x[0] for x in outcomes)==["conflict","held"],outcomes
    with scope(tenant):
        ledger=inventory.lookup(tenant,arrival=a,departure=b,guests=2,category="comfort")
        assert ledger["status"]=="unavailable"
        ident=next(x[1] for x in outcomes if x[0]=="held")
        inventory.change(tenant,actor,{"action":"cancel","hold_id":ident})
        assert inventory.lookup(tenant,arrival=a,departure=b,guests=2,category="comfort")["status"]=="available"
    print(f"LOCAL ONLY: {N}/{N} view reads across {WORKERS} workers, median {statistics.median(values):.2f} ms, "
          f"p95 {values[math.ceil(len(values)*.95)-1]:.2f} ms, wall {wall:.3f} s; "
          "no hold/submission from reads; 2 competing writes -> 1 hold/1 conflict; cancel recovered stock. Not production throughput.")
if __name__=="__main__":
    from django.db import connections
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,secrets.token_hex(12))
        try:verify()
        finally:connections.close_all()
