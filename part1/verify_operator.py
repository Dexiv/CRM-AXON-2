"""Disposable PostgreSQL integration for the real operator role and lifecycle routes."""
from datetime import date,timedelta
import secrets
from uuid import uuid4
import stand
from tools import local


def verify(pin,owner):
    from django.test import Client
    from django.utils import timezone
    from team_admin import apply_change
    base="/api/nomad-lab"
    def browser(name=None):
        c=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
        csrf=c.get("/api/csrf").json()["csrf"]
        if name:
            r=c.post("/api/login",{"username":name,"password":pin},content_type="application/json",HTTP_X_CSRFTOKEN=csrf)
            assert r.status_code==200,r.status_code
            csrf=r.json()["csrf"]
        return c,csrf
    def get(b,path,**headers): return b[0].get(base+path,**headers)
    def data(b,path,**headers):
        r=get(b,path,**headers)
        assert r.status_code==200,(path,r.status_code,r.content[:500])
        return r.json()
    def post(b,path,body,**headers):
        return b[0].post(base+path,body,content_type="application/json",HTTP_X_CSRFTOKEN=b[1],**headers)
    guest,admin,emp,other,foreign=browser(),browser("demo"),browser("employee"),browser("employee_b"),browser("admin2")
    def opened(profile):
        r=post(guest,"/chats",{"profile":profile,"opening_key":secrets.token_hex(32)})
        assert r.status_code==200,r.content
        return r.json()
    def turn(who,chat,action,**body):
        r=post(who,"/chats/"+chat["id"],{"action":action,"case_id":chat["case_id"],"event_id":str(uuid4()),**body},
              **({"HTTP_X_CHAT_TOKEN":chat["token"]} if who is guest else {}))
        assert r.status_code==200,(action,r.status_code,r.content[:500])
        return r.json()
    def row(who,chat):
        rows=data(who,"/part1/queue?closed=all&case="+chat["case_id"])["cases"]
        return rows[0] if rows else None
    def exact(who,chat):
        return data(who,"/part1/inbox?chat="+chat["id"])["conversations"]
    sport=opened("sport")
    assert row(admin,sport)["profile"]=="sport"
    assert row(emp,sport) is None and exact(emp,sport)==[]
    assert turn(guest,sport,"handoff")["mode"]=="waiting"
    visible=row(emp,sport)
    assert visible["work"]["code"]=="takeover" and visible["openable"] is False
    assert all(visible[k] is None for k in ("customer","deal_stage","lifecycle","origin_id","replacement_id","due_at"))
    offered=exact(emp,sport)[0]
    assert offered["profile"]=="sport" and not offered["openable"] and offered["preview"] is None
    assert offered["cases"][0]["stage"] is None and offered["cases"][0]["request"] is None
    assert get(emp,"/part1/inbox/"+sport["id"]).status_code==404
    for path in ("/part1/inbox?chat="+sport["id"],"/part1/queue?case="+sport["case_id"]):
        assert get(admin,path,HTTP_X_CHAT_TOKEN=sport["token"]).status_code==403
        assert get(foreign,path).status_code==403
    assert turn(emp,sport,"take")["mode"]=="human"
    assert row(emp,sport)["work"]["code"]=="collect"
    assert exact(other,sport)==[] and row(other,sport) is None
    assert data(emp,"/part1/inbox/"+sport["id"])["profile"]=="sport"
    due=(timezone.now()-timedelta(days=1)).isoformat()
    r=post(emp,"/part1/cases/"+sport["case_id"]+"/service",{"action":"due","due":due,"expected":0})
    assert r.status_code==200,r.content
    assert row(emp,sport)["overdue"]
    assert sport["case_id"] in {x["id"] for x in data(emp,"/part1/queue?profile=sport&closed=0&overdue=1")["cases"]}
    # Disable the current owner in this disposable fixture. No direct user mutation in actual app.
    with local.connect(owner) as db:
        apply_change(db,"nomad-lab","employee","disable")
    admin_row=row(admin,sport)
    assert admin_row["work"]["code"]=="recovery"
    thread=data(admin,"/part1/inbox/"+sport["id"])
    assert thread["owner_unavailable"]
    recover=post(admin,"/chats/"+sport["id"],{"action":"recover_owner","expected_owner":thread["owner"],
                 "expected_epoch":thread["epoch"],"event_id":str(uuid4())})
    assert recover.status_code==200,recover.content
    assert row(admin,sport)["work"]["code"]=="collect"
    assert get(emp,"/part1/inbox/"+sport["id"]).status_code==403

    # Actual accepted guest request and pending cancellation via established API.
    hotel=opened("hotel")
    arrival=date.fromisoformat(data(admin,"/part1/me")["arrival"])
    facts=dict(category="Twin",adults=2,rooms=1,children_ages="none",
               check_in=arrival.isoformat(),check_out=(arrival+timedelta(days=2)).isoformat())
    offer=turn(guest,hotel,"quote",fields=facts).get("offer")
    assert offer, "Expected published test-fixture quote"
    accepted=turn(guest,hotel,"accept",offer_id=offer["id"],fields={"contact":"operator-test@example.invalid"})
    assert accepted["stage"]=="requested"
    assert row(other,hotel)["work"]["code"]=="sales"
    assert row(admin,hotel)["work"]["code"]=="sales_admin"
    assert hotel["case_id"] in {r["id"] for r in data(other,"/part1/queue?profile=hotel&closed=0&attention=sales")["cases"]}
    turn(guest,hotel,"request_cancel",offer_id=offer["id"],expected_revision=0)
    assert row(admin,hotel)["work"]["code"]=="review_change"
    current=data(admin,"/cases/"+hotel["case_id"]+"/aftercare")["aftercare"]
    r=post(admin,"/cases/"+hotel["case_id"]+"/aftercare",
        {"action":"approve","offer_id":offer["id"],"expected_revision":current["revision"],"reason":"Synthetic review only","event_id":str(uuid4())})
    assert r.status_code==200,r.content
    assert row(admin,hotel)["work"]["code"]=="cancelled"
    deal=data(admin,"/cases/"+hotel["case_id"]+"/deal")
    lost=next((o for o in deal["available"] if o["kind"]=="lost"),None)
    assert lost
    r=post(admin,"/cases/"+hotel["case_id"]+"/deal",{"to":lost["to"],"expected_revision":deal["revision"],
        "expected_case_revision":deal["case_revision"],"reason":"Synthetic cancellation closure","event_id":str(uuid4())})
    assert r.status_code==200,r.content
    assert row(admin,hotel)["work"]["code"]=="lost"
    print("PASS: exact scoped sport/hotel dialog links, masked queue-only case, take/owner isolation, overdue, disabled-owner recovery, actual guest consent/sales/aftercare/terminal transition; no external services")


if __name__=="__main__":
    from django.db import connections
    with local.cluster(local.WIN_BIN) as owner:
        pin=secrets.token_hex(12)
        stand.initialize(owner,pin)
        try: verify(pin,owner)
        finally: connections.close_all()
