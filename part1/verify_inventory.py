"""End-to-end contract on the disposable PostgreSQL stand, with its real restricted role.

Run from part1: uv run --no-project --python 3.12 --with-requirements ../requirements.txt
python -B verify_inventory.py. No external channel, PMS, model or real reservation is called.
"""
from datetime import timedelta
import secrets
from uuid import uuid4

import stand
from tools import local


def verify(owner, pin):
    from django.test import Client
    from django.utils import timezone
    from ops import report
    org, other = "/api/nomad-lab/part1/inventory", "/api/steppe-hostel/part1/inventory"
    def browser(name=None):
        client=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
        token=client.get("/api/csrf").json()["csrf"]
        if name:
            result=client.post("/api/login",{"username":name,"password":pin},
                               content_type="application/json",HTTP_X_CSRFTOKEN=token)
            assert result.status_code == 200
            token=result.json()["csrf"]
        return client,token
    def post(user,route,body):
        return user[0].post(route,body,content_type="application/json",HTTP_X_CSRFTOKEN=user[1])
    now=timezone.localdate()
    query={"arrival":(now+timedelta(days=1)).isoformat(),"departure":(now+timedelta(days=3)).isoformat(),
           "guests":2,"category":"comfort"}
    guest,admin,emp,other_admin=browser(),browser("demo"),browser("employee"),browser("admin2")
    assert guest[0].get(org,query).status_code==403
    assert admin[0].get(org,query,HTTP_X_CHAT_TOKEN="synthetic").status_code==403
    assert admin[0].get(org,{**query,"category":["comfort","family"]}).status_code==400
    room=admin[0].get(org,query).json()
    assert room["status"]=="available" and room["can_manage"] and room["source"]=="local_demo",room
    assert emp[0].get(org,query).json()["can_manage"] is False
    assert other_admin[0].get(other,query).json()["source"]=="none"
    assert other_admin[0].get(org,query).status_code==403
    optional={**query,"options":"1","adults_only":"1","nearby":"1"}
    rich=emp[0].get(org,optional).json()
    assert rich["status"]=="available" and rich["can_manage"] is False and rich["quotes"][0]["status"]=="unknown"
    assert "quotes" not in room and "alternatives" not in room
    assert admin[0].get(org,{**query,"nearby":"1"}).status_code==400
    assert admin[0].get(org,{**query,"options":"true"}).status_code==400
    foreign=other_admin[0].get(other,optional).json()
    assert foreign["status"]=="unknown" and foreign["alternatives"]==[]
    cmd=dict(query,action="hold",request_id=str(uuid4()))
    assert post(emp,org+"/holds",cmd).status_code==403
    assert admin[0].post(org+"/holds",cmd,content_type="application/json").status_code==403
    held=post(admin,org+"/holds",cmd)
    assert held.status_code==200, held.content
    ref=held.json()["hold"]["id"]
    assert post(admin,org+"/holds",cmd).json()["duplicate"] is True
    assert post(admin,org+"/holds",{**cmd,"guests":3}).status_code==409
    assert admin[0].get(org,query).json()["status"]=="unavailable"
    rich=admin[0].get(org,optional).json()
    assert rich["status"]=="unavailable" and rich["alternatives"]
    assert len(rich["alternatives"])<=6 and all(a["available_units"]>0 and a["guests"]==2 for a in rich["alternatives"])
    assert emp[0].get(org,query).json()["holds"]==[]
    assert post(admin,org+"/holds",{"action":"confirm","hold_id":ref}).json()["hold"]["state"]=="confirmed"
    assert post(admin,org+"/holds",{"action":"cancel","hold_id":ref}).json()["hold"]["state"]=="cancelled"
    assert admin[0].get(org,query).json()["status"]=="available"
    calendar_query={k:query[k] for k in ("arrival","departure")}
    assert guest[0].get(org+"/calendar",calendar_query).status_code==403
    assert admin[0].get(org+"/calendar",calendar_query,HTTP_X_CHAT_TOKEN="synthetic").status_code==403
    view=admin[0].get(org+"/calendar",calendar_query).json()
    employee=emp[0].get(org+"/calendar",calendar_query).json()
    assert view["status"]=="known" and len(view["units"])==6 and view["days"]==employee["days"]
    assert employee["units"]==employee["history"]==employee["events"]==[] and employee["can_manage"] is False
    assert other_admin[0].get(org+"/calendar",calendar_query).status_code==403
    assert other_admin[0].get(other+"/calendar",calendar_query).json()["status"]=="unknown"
    # Atomic overlapping replacement on the local ledger; no actual supplier interactions.
    original={**cmd,"request_id":str(uuid4())}
    h=post(admin,org+"/holds",original).json()["hold"]
    change={"action":"reschedule","hold_id":h["id"],"expected_state":h["state"],"expected_version":h["version"],
            "arrival":(now+timedelta(days=2)).isoformat(),"departure":(now+timedelta(days=4)).isoformat(),
            "guests":2,"category":"comfort","request_id":str(uuid4())}
    assert post(emp,org+"/holds",change).status_code==403
    moved=post(admin,org+"/holds",change)
    assert moved.status_code==200,moved.content
    successor=moved.json()["hold"]
    assert successor["replaces_id"]==h["id"] and successor["expires_at"]==h["expires_at"]
    assert post(admin,org+"/holds",change).json()["duplicate"] is True
    replay=post(admin,org+"/holds",original).json()["hold"]
    assert replay["state"]=="cancelled" and replay["replaced_by_id"]==successor["id"]
    view=admin[0].get(org+"/calendar",{**calendar_query,"departure":change["departure"]}).json()
    assert any(e["action"]=="reschedule" and e["hold_id"]==successor["id"] for e in view["events"])
    assert post(admin,org+"/holds",{"action":"cancel","hold_id":successor["id"]}).status_code==200
    assert not report(owner)["findings"]
    # The same runtime DB role used by the server sees only tenant-scoped rows.
    with local.connect(stand.RUNTIME) as db:
        rows=db.execute("SELECT slug,id FROM axon_organization WHERE slug IN ('nomad-lab','steppe-hostel')").fetchall()
        ids=dict(rows)
        assert db.execute("SELECT count(*) FROM axon_inventoryunit").fetchone()==(0,)
        for slug,expected in (("nomad-lab",6),("steppe-hostel",0)):
            with db.transaction():
                db.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(ids[slug])])
                assert db.execute("SELECT count(*) FROM axon_inventoryunit").fetchone()==(expected,)
    print("PASS: restricted-role real PG; tenant-scoped reads, role/CSRF checks, "
          "idempotent hold/confirm/cancel/reschedule, calendar/history, RLS report and no external PMS operations.")


if __name__=="__main__":
    from django.db import connections
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        try:
            stand.initialize(owner,pin)
            verify(owner,pin)
        finally:
            connections.close_all()
