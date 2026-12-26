"""Restricted-role integration: guest → scoped handoff → staff-record draft, no actual booking."""
from datetime import timedelta
from uuid import uuid4
from unittest.mock import patch
import secrets

import stand
from tools import local


def verify(pin):
    from django.test import Client
    from django.utils import timezone
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Case,Submission,Operation
    from axon.workflow import Pending
    base="/api/nomad-lab"
    def browser(name=None):
        c=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
        csrf=c.get("/api/csrf").json()["csrf"]
        if name:
            r=c.post("/api/login",{"username":name,"password":pin},content_type="application/json",HTTP_X_CSRFTOKEN=csrf)
            assert r.status_code==200,r.status_code
            csrf=r.json()["csrf"]
        return c,csrf
    def get(b,url,**headers): return b[0].get(url,**headers)
    def post(b,url,data,**headers): return b[0].post(url,data,content_type="application/json",HTTP_X_CSRFTOKEN=b[1],**headers)
    guest,admin,emp,other,foreign=browser(),browser("demo"),browser("employee"),browser("employee_b"),browser("admin2")
    def open_guest():
        r=post(guest,base+"/chats",{"profile":"hotel","opening_key":secrets.token_hex(32)})
        assert r.status_code==200
        return r.json()
    def gr(chat,data,case_id=None):
        payload={**data,"event_id":str(uuid4())}
        if data["action"]!="new_case":
            payload["case_id"]=case_id or chat["case_id"]
        r=post(guest,base+"/chats/"+chat["id"],payload,HTTP_X_CHAT_TOKEN=chat["token"])
        assert r.status_code==200,(r.status_code,r.content[:300])
        return r.json()
    def staff_command(b,chat,action):
        return post(b,base+"/chats/"+chat["id"],{"action":action,"case_id":chat["case_id"],"event_id":str(uuid4())})
    def context(case_id):return base+"/part1/cases/"+case_id+"/handoff-context"
    def intake(case_id):return base+"/part1/intake/"+case_id+"/dialogue"
    first=timezone.localdate()+timedelta(days=1);last=first+timedelta(days=2)
    # Exact no-package request with a capacity mismatch. Scope stays on case A.
    with patch.object(Pending,"resolve",side_effect=AssertionError("test must not hit model")):
        chat=open_guest();a=chat["case_id"]
        facts={"check_in":first.isoformat(),"check_out":last.isoformat(),"rooms":1,"adults":4,"children_ages":"none","category":"Double"}
        failed=gr(chat,{"action":"quote","fields":facts})
        assert failed.get("offer") is None and failed["mode"]=="auto"
        answer=gr(chat,{"action":"message","text":"А можно на те же даты без пакета?"})
        assert answer["mode"]=="auto" and answer["availability"]["details"]["availability_reason"]=="capacity"
        sibling=gr(chat,{"action":"new_case"})["case_id"]
        assert get(guest,context(a),HTTP_X_CHAT_TOKEN=chat["token"]).status_code==403
        assert get(admin,context(a),HTTP_X_CHAT_TOKEN=chat["token"]).status_code==403
        assert get(emp,context(a)).status_code==404
        assert get(foreign,context(a).replace("nomad-lab","steppe-hostel")).status_code==404
        assert not get(admin,context(sibling)).json()["applicable"]
        early=post(admin,intake(a),{"facts":{},"event_id":str(uuid4())})
        assert early.status_code==409,early.content
        hand=gr(chat,{"action":"handoff"})
        assert hand["mode"]=="waiting"
        packet=get(admin,context(a)).json()
        assert packet["handoff_reason"]=="guest_requested" and packet["rate_preference"]=="standard"
        assert packet["request"]=={"arrival":facts["check_in"],"departure":facts["check_out"],"guests":4,"category":"standard_double"}
        assert packet["evidence"]["need"]=="capacity" and packet["evidence"]["state"]=="fresh_snapshot"
        assert packet["draft_fields"]["adults"]==4 and packet["draft_fields"]["children_ages"]=="none"
        assert packet["draft_fields"]["check_in"]==facts["check_in"] and packet["event_ref"] and packet["message_seq"]
        assert get(admin,context(sibling)).json()["evidence"] is None
        assert get(admin,context(sibling)).json()["request"]=={}
        assert post(admin,intake(a),{"facts":{},"event_id":str(uuid4())}).status_code==409 # not taken
        assert get(emp,context(a)).status_code==404
        with patch.object(timezone,"now",return_value=timezone.now()+timedelta(minutes=6)):
            stale=get(admin,context(a)).json()
            assert stale["evidence"]["state"]=="stale"
            assert stale["draft_fields"]["check_in"]==facts["check_in"] # requested intent only
        took=staff_command(emp,chat,"take")
        assert took.status_code==200,took.content
        assert get(other,context(a)).status_code==404
        assert get(emp,context(a)).json()["case_id"]==a
        assert get(emp,context(sibling)).json()["request"]=={}
        form=get(emp,intake(a)).json()
        assert form["allowed"] and form["origin"]=="web_dialogue"
        assert not get(emp,intake(sibling)).json()["allowed"]
        assert post(admin,intake(a),{"facts":{},"event_id":str(uuid4())}).status_code==409 # admin not assigned
        body={"facts":packet["draft_fields"],"comment":"Учебная запись сотрудника","event_id":str(uuid4())}
        made=post(emp,intake(a),body)
        assert made.status_code==200,made.content
        assert made.json()["source_title"]=="Веб-чат"
        again=post(emp,intake(a),body)
        assert again.status_code==200 and again.json()["duplicate"]
        assert post(emp,intake(a),{**body,"event_id":str(uuid4())}).status_code==409
        # No guest consent/actual booking was manufactured; public case fields unchanged.
        with transaction.atomic():
            tenant=scope("nomad-lab")
            assert not Submission.objects.filter(tenant=tenant,case_id=a).exists()
            assert not Operation.objects.filter(tenant=tenant,case_id=a,kind__in=("request","reserve","manual_confirm")).exists()
            case=Case.objects.get(tenant=tenant,pk=a)
            assert all(case.fields[k]==v for k,v in facts.items())
        inbox=get(emp,base+"/part1/inbox/"+chat["id"]).json()
        assert inbox["channel"]=="web"
        # A guest-accepted request may not be duplicated as staff intake.
        accepted=open_guest()
        quote=gr(accepted,{"action":"quote","fields":{**facts,"adults":2,"category":"Twin"}})
        if quote.get("offer"):
            result=gr(accepted,{"action":"accept","offer_id":quote["offer"]["id"],"fields":{"contact":"staff-test@example.invalid"}})
            blocked=get(admin,intake(accepted["case_id"])).json()
            assert blocked["reason"]=="guest_request_exists",blocked
            assert post(admin,intake(accepted["case_id"]),{"facts":{},"event_id":str(uuid4())}).status_code==409
        else:
            # The stand fixture's published price calendar may exclude this period.
            # Exercise the same real guard on a persisted synthetic Submission in the temporary database.
            from axon.models import Submission
            with transaction.atomic():
                tenant=scope("nomad-lab")
                case=Case.objects.get(tenant=tenant,pk=accepted["case_id"])
                Submission.objects.create(tenant=tenant,case=case,action_key="test-"+str(uuid4()),snapshot={})
            blocked=get(admin,intake(accepted["case_id"])).json()
            assert blocked["reason"]=="guest_request_exists",blocked
    print("PASS: restricted-role case-specific handoff, guest/foreign/other staff denial, stale evidence, exact no-package, sibling isolation, explicit take+staff record/idempotency, no guest consent/booking.")


if __name__=="__main__":
    from django.db import connections
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,pin)
        try:
            verify(pin)
        finally:
            connections.close_all()
