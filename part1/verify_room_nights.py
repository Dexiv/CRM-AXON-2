"""Bounded local snapshot read/reschedule stress on disposable PostgreSQL.

No production load, external PMS/model, or real hotel activity. Exactly
20 read samples / four workers, six synthetic reschedules in a fifth.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4
import math
import secrets
import statistics

import stand
from tools import local
from verify_holiday_policy import scope
from room_night_metrics import aggregate


def verify():
    from django.db import connections
    from django.utils import timezone
    from axon.models import Organization,Membership,InventoryLedger,InventoryHold,Submission
    from axon import inventory
    from axon.inventory_calendar import calendar

    tenant=Organization.objects.get(slug="nomad-lab")
    actor=Membership.objects.get(tenant=tenant,role="admin")
    with scope(tenant):
        t=InventoryLedger.objects.get(tenant=tenant).start
        before_submissions=Submission.objects.filter(tenant=tenant).count()
    a=t+timedelta(days=10); b=a+timedelta(days=1); c=b+timedelta(days=1)

    def read(start=a,end=c):
        dates={"arrival":start.isoformat(),"departure":end.isoformat()}
        with scope(tenant):
            evidence=calendar(tenant,actor,**dates,include_details=False)
            assert not evidence["history"] and not evidence["units"] and not evidence["events"]
            return aggregate(evidence,**dates)

    def reserve(start,end):
        with scope(tenant):
            return inventory.change(tenant,actor,{"action":"hold","arrival":start.isoformat(),"departure":end.isoformat(),
                       "category":"comfort","guests":2,"request_id":str(uuid4())})["hold"]

    # Separate scope, simulate clock advancing past TTL; no sleep or mutable
    # production timestamp. Cancel under the actual clock to clean fixture.
    expiry=reserve(c,c+timedelta(days=1))
    assert read(c,c+timedelta(days=1))["counts"]["held"]==1
    future=timezone.now()+timedelta(minutes=16)
    with patch.object(timezone,"now",return_value=future):
        expired=read(c,c+timedelta(days=1))
        assert expired["status"]=="known" and expired["counts"]["held"]==0 and expired["counts"]["free"]==5
    with scope(tenant):
        inventory.change(tenant,actor,{"action":"cancel","hold_id":expiry["id"]})

    h=reserve(a,b)
    with scope(tenant):
        h=inventory.change(tenant,actor,{"action":"confirm","hold_id":h["id"]})["hold"]
    barrier=Barrier(5)
    def reader(_i):
        values=[]
        try:
            barrier.wait(timeout=12)
            for _ in range(5):
                start=perf_counter()
                value=read()
                values.append((perf_counter()-start)*1000)
                assert value["status"]=="known"
                assert value["counts"]=={"gross":12,"supply":10,"out_of_service":2,"free":9,"held":0,"confirmed":1},value["counts"]
                # Consistent before or after the writer, never gap or double allocation.
                assert sorted(d["counts"]["confirmed"] for d in value["days"])==[0,1]
            return values
        finally:connections.close_all()
    def writer(current):
        try:
            barrier.wait(timeout=12)
            for i in range(6):
                start,end=(b,c) if i%2==0 else (a,b)
                with scope(tenant):
                    current=inventory.change(tenant,actor,{"action":"reschedule","hold_id":current["id"],
                            "expected_state":"confirmed","expected_version":current["version"],
                            "arrival":start.isoformat(),"departure":end.isoformat(),"guests":2,
                            "category":"comfort","request_id":str(uuid4())})["hold"]
            return current
        finally:connections.close_all()

    start=perf_counter()
    with ThreadPoolExecutor(max_workers=5) as pool:
        pending=[pool.submit(reader,i) for i in range(4)]
        move=pool.submit(writer,h)
        values=sorted(ms for f in pending for ms in f.result(timeout=40))
        final=move.result(timeout=40)
    wall=perf_counter()-start
    assert len(values)==20
    with scope(tenant):
        inventory.change(tenant,actor,{"action":"cancel","hold_id":final["id"]})
        assert Submission.objects.filter(tenant=tenant).count()==before_submissions
        assert not InventoryHold.objects.filter(tenant=tenant,arrival__lt=c,departure__gt=a,state__in=("held","confirmed")).exists()
    assert read()["counts"]=={"gross":12,"supply":10,"out_of_service":2,"free":10,"held":0,"confirmed":0}
    print(f"PASS ROOM-NIGHTS LOCAL ONLY: 20/20 consistent reads, four readers + six synthetic reschedules; "
          f"median {statistics.median(values):.2f} ms, p95 {values[math.ceil(.95*len(values))-1]:.2f} ms, wall {wall:.3f} s. "
          "TTL expiry ignored correctly, no submissions, cancel restored all stock; not production load.",flush=True)


if __name__=="__main__":
    from django.db import connections
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,secrets.token_hex(12))
        try:verify()
        finally:connections.close_all()
