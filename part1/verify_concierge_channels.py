"""Fake signed Telegram input and fake delivery through actual workflow/queue/revalidation."""
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4
import os,secrets

import stand
from tools import local


def verify(pin):
    from django.test import Client
    from django.utils import timezone
    from axon.channels import worker, transport
    from axon.workflow import Pending
    from axon.models import ChannelThread
    admin=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
    token=admin.get("/api/csrf").json()["csrf"]
    r=admin.post("/api/login",{"username":"demo","password":pin},content_type="application/json",HTTP_X_CSRFTOKEN=token)
    assert r.status_code==200
    token=r.json()["csrf"]
    base="/api/nomad-lab/channels"
    def post(url,data):
        return admin.post(url,data,content_type="application/json",HTTP_X_CSRFTOKEN=token)
    channel=post(base,{"provider":"telegram","account":"7000000098","profile":"hotel"}).json()
    channel_id=UUID(channel["id"]);prefix="AXON_CHANNEL_"+channel_id.hex.upper()+"_"
    secret="synthetic-"+secrets.token_urlsafe(10)
    env={prefix+"SECRET":secret,prefix+"TOKEN":"fake-token",prefix+"ALLOW_SEND":"1"}
    visitor=Client(HTTP_HOST="127.0.0.1")
    start=(timezone.localdate()+timedelta(days=1)).isoformat()
    end=(timezone.localdate()+timedelta(days=3)).isoformat()
    text=f"Есть ли Standard Twin с {start} по {end} для 2 взрослых?"
    messages=[]
    def send(**kw):
        messages.append(kw["text"])
        return str(1000+len(messages))
    def emit(seq,peer):
        data={"update_id":seq,"message":{"message_id":seq,"date":int(timezone.now().timestamp()),
              "text":text,"from":{"id":peer,"is_bot":False},"chat":{"id":peer,"type":"private"}}}
        r=visitor.post(channel["callback"],data,content_type="application/json",
                       HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=secret)
        assert r.status_code==200,(r.status_code,r.content[:400])
        assert worker.process_one("nomad-lab",channel_id)
    with patch.dict(os.environ,env),patch.object(Pending,"resolve",side_effect=AssertionError("model called")),patch.object(transport,"send",side_effect=send):
        enabled=post(base+"/"+str(channel_id),{"enabled":True})
        assert enabled.status_code==200,enabled.content
        emit(1,555000000101)
        assert worker.deliver_one("nomad-lab",channel_id)
        assert len(messages)==1 and "10000.00 KGS" in messages[0],messages
        emit(2,555000000102)
        clock=timezone.now()+timedelta(minutes=6)
        with patch.object(timezone,"now",return_value=clock):
            assert worker.deliver_one("nomad-lab",channel_id)
        assert len(messages)==1,"obsolete message reached fake transport"
        # Still-fresh text but a new confirmed fact: another operator consumes
        # the last suitable unit before dispatch. Recheck must suppress it too.
        emit(3,555000000103)
        hold=post("/api/nomad-lab/part1/inventory/holds",{"action":"hold","request_id":str(uuid4()),
                  "arrival":start,"departure":end,"guests":2,"category":"standard_twin"})
        assert hold.status_code==200,hold.content
        assert worker.deliver_one("nomad-lab",channel_id)
        assert len(messages)==1,"now-occupied room reached fake transport"
        from django.db import transaction
        from axon.channels.http import scope
        with transaction.atomic():
            tenant=scope("nomad-lab")
            for peer in ("555000000102","555000000103"):
                mode=ChannelThread.objects.get(tenant=tenant,channel_id=channel_id,sender=peer).conversation.mode
                assert mode=="waiting",mode
    print("PASS: signed synthetic Telegram → shared guest concierge → checked fake delivery; expired and newly occupied replies suppressed; no model.")

if __name__=="__main__":
    from django.db import connections
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,pin)
        try:
            verify(pin)
        finally:
            connections.close_all()
