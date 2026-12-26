"""Real web-chat entry with a synthetic OFFLINE Gemini transport, no real key or channel."""
from datetime import timedelta
import secrets,os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import stand
from tools import local


def verify():
    from django.test import Client
    from django.utils import timezone
    from django.conf import settings
    from stand_channels import start_manual,make_gemini_post,MODEL_RUNTIME
    import stand_channels
    calls=[]
    def exchange(*args):
        calls.append(1)
        return 401,b'{"error":{"message":"provider-controlled details must not surface"}}'
    def adapter(model,*,budget=None):
        return make_gemini_post(model,exchange=exchange,budget=budget)
    base="/api/nomad-lab"
    visitor=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
    csrf=visitor.get("/api/csrf").json()["csrf"]
    def post(path,payload,**headers):
        return visitor.post(base+path,payload,content_type="application/json",HTTP_X_CSRFTOKEN=csrf,**headers)
    def open_guest():
        r=post("/chats",{"profile":"hotel","opening_key":secrets.token_hex(32)})
        assert r.status_code==200,r.status_code
        return r.json()
    def msg(chat,text):
        r=post("/chats/"+chat["id"],{"action":"message","case_id":chat["case_id"],"event_id":str(uuid4()),"text":text},
               HTTP_X_CHAT_TOKEN=chat["token"])
        assert r.status_code==200,r.status_code
        return r.json()
    with TemporaryDirectory() as work, patch.object(stand_channels,"make_gemini_post",adapter), \
         patch.object(stand_channels,"start_telegram",side_effect=AssertionError("channel started")):
        env=Path(work)/".env.stand"
        # NOT the real project key, other settings invalid on purpose; web-only ignores them.
        env.write_text("GEMINI_API_KEY=synthetic-key-only\nTELEGRAM_BOT_TOKEN=bad\nMODEL_TRACE=1\n")
        stop=start_manual(env,0,web_only=True,max_model_requests=1)
        try:
            guide=visitor.get(base+"/part1/web-chat?profile=hotel&include=property").json()
            assert guide["provider"]=="configured" and guide["providerName"]=="gemini" and set(guide["greetings"])=={"ru","en","ky"}
            for opener in ("Здравствуйте, хочу номер на двоих","Саламатсызбы, эки чоң кишиге бөлмө керек.","Hello, I need a room for 2 adults"):
                c=open_guest()
                a=msg(c,opener)
                assert a["mode"]=="auto" and a["availability"]["decision"]=="clarify",a
                assert not calls
                day=timezone.localdate();begin=(day+timedelta(days=1)).isoformat();end=(day+timedelta(days=3)).isoformat()
                b=msg(c,f"с {begin} по {end} категория Standard Twin")
                assert b["mode"]=="auto" and b["availability"]["decision"]=="available",b
            assert calls==[]
            c=open_guest()
            failed=msg(c,"Can you recommend a trip itinerary?")
            assert len(calls)==1 and MODEL_RUNTIME["budget"].attempts==1
            assert failed["mode"]=="waiting" and "staff" in failed["queue_notice"].lower(),failed
        finally:
            stop()
    print("PASS: web-only startup ignores unrelated integration settings; RU/KY/EN openings and dates grounded; model 401 → explicit localized queue; no live traffic.")

if __name__=="__main__":
    from django.db import connections
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,secrets.token_hex(12))
        try:
            verify()
        finally:
            connections.close_all()
