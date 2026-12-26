"""Exercise the actual offline-preview and normal guest-message endpoints against an isolated local PostgreSQL.

From part1: uv run --no-project --python 3.12 --with-requirements ../requirements.txt python -B verify_guest_availability.py
No model, external messaging, external PMS, local .env, or real bookings.
"""
from datetime import timedelta
import secrets
from unittest.mock import patch
from uuid import uuid4

import stand
from tools import local


def verify():
    from django.test import Client
    from django.utils import timezone
    from axon.models import Organization
    from axon.workflow import Pending

    visitor = Client(HTTP_HOST="127.0.0.1", enforce_csrf_checks=True)
    csrf = visitor.get("/api/csrf").json()["csrf"]
    def post(url, body, **headers):
        return visitor.post(url,body, content_type="application/json", HTTP_X_CSRFTOKEN=csrf, **headers)
    base = "/api/nomad-lab"
    url = base + "/part1/availability/ask"
    def open_guest(slug="nomad-lab"):
        r = post(f"/api/{slug}/chats",{"profile":"hotel", "opening_key":secrets.token_hex(32)})
        assert r.status_code == 200, r.status_code
        return r.json()
    def msg(chat, text, slug="nomad-lab", event=None):
        r = post(f"/api/{slug}/chats/"+chat["id"],{"action":"message","text":text,"case_id":chat["case_id"],
                 "event_id":str(event or uuid4())},HTTP_X_CHAT_TOKEN=chat["token"])
        assert r.status_code == 200, (r.status_code,r.content[:250])
        return r.json()
    day = timezone.localdate()
    start, end = ((day+timedelta(days=n)).isoformat() for n in (7, 9))
    free_start, free_end = ((day+timedelta(days=n)).isoformat() for n in (10, 11))
    busy = f"Есть ли Comfort с {start} по {end} для 2 гостей?"
    free = f"Проверь наличие номеров с {free_start} по {free_end} для 2 гостей. Категория: Comfort"
    # No tokens, conversation creation, real services or bookings for stateless preview.
    with patch.object(Pending,"resolve",side_effect=AssertionError("availability reached model transport")):
        r = post(url,{"profile":"hotel","text":busy})
        assert r.status_code == 200 and r.json()["decision"]=="unavailable", (r.status_code,r.content[:500])
        assert r.json()["source"]=="local_demo" and r.json()["checked_at"] and "context" not in r.json()
        assert post(url,{"profile":"hotel","text":free}).json()["decision"]=="available"
        assert post(url,{"profile":"hotel","text":busy+" Вид на море."}).json()["decision"] in ("handoff","clarify")
        assert post(url,{"profile":"hotel","text":"Есть ли свободные номера?"}).json()["decision"]=="clarify"
        assert post(url,{"profile":"sport","text":busy}).status_code==404
        assert post(url.replace("nomad-lab","steppe-hostel"),{"profile":"hotel","text":busy}).status_code==404
        assert post(url,{"profile":"hotel","text":busy,"source":"pms_snapshot"}).status_code==400
        assert visitor.post(url,{"profile":"hotel","text":busy},content_type="application/json").status_code==403
        # Typed form and natural multi-turn preview are the same read-only evidence, no PII writes.
        first=(day+timedelta(days=1)).isoformat();last=(day+timedelta(days=3)).isoformat()
        q={"arrival":first,"departure":last,"guests":2,"category":"standard_twin"}
        result=post(url,{"profile":"hotel","query":q,"language":"en"})
        assert result.status_code==200 and result.json()["decision"]=="available",result.content
        assert result.json()["details"]["quotes"][0]["status"]=="unknown"
        priced=post(url,{"profile":"hotel","query":{**q,"adults_only":True},"language":"ru"})
        assert priced.status_code==200 and priced.json()["details"]["quotes"][0]["status"]=="priced",priced.content
        amount={i["total"] for i in priced.json()["details"]["quotes"][0]["options"]}
        assert "10000.00" in amount,amount
        part=post(url,{"profile":"hotel","text":"Есть ли Standard Twin?","language":"en"}).json()
        assert part["decision"]=="clarify" and part["context_token"]
        second=post(url,{"profile":"hotel","text":f"from {first} to {last} for 2 adults",
                         "language":"en","context_token":part["context_token"]}).json()
        assert second["decision"]=="available" and second["details"]["quotes"][0]["status"]=="priced",second
        assert post(url,{"profile":"hotel","text":"yes","context_token":part["context_token"]+"a"}).status_code==400
        other_browser=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
        csrf2=other_browser.get("/api/csrf").json()["csrf"]
        assert other_browser.post(url,{"profile":"hotel","text":"yes","context_token":part["context_token"]},
                                  content_type="application/json", HTTP_X_CSRFTOKEN=csrf2).status_code==400
        unavailable=post(url,{"profile":"hotel","query":{"arrival":start,"departure":end,"guests":2,
                          "category":"comfort","nearby":True,"adults_only":True}}).json()
        assert unavailable["decision"]=="unavailable" and unavailable["details"]["alternatives"],unavailable
        chat = open_guest()
        question = msg(chat,"Есть ли свободные номера?")
        assert question["availability"]["decision"]=="clarify" and question["mode"]=="auto", question
        answer = msg(chat,f"Comfort с {start} по {end} для двух гостей")
        assert answer["availability"]["decision"]=="unavailable" and answer["mode"]=="auto", answer
        ev = uuid4()
        avail = msg(chat,free,event=ev)
        assert avail["availability"]["decision"]=="available" and "не бронь" in avail["reply"]
        assert msg(chat,free,event=ev).get("duplicate") is True
        history = visitor.get(base+"/chats/"+chat["id"],{"case_id":chat["case_id"]},HTTP_X_CHAT_TOKEN=chat["token"]).json()
        assert [m["author"] for m in history["messages"]].count("client")==3
        assert history["fields"]=={} and not any(m["author"]=="employee" for m in history["messages"])
        other = open_guest("steppe-hostel")
        unknown = msg(other,free,"steppe-hostel")
        assert unknown["availability"]["decision"]=="unknown" and "учебному реестру" not in unknown["reply"]
        # A purely synthetic producer export, not connected to a hotel. Exercise the same deployed
        # code branch through the real guest message API; never echo an internal room identifier.
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from django.test import override_settings
        tenant_id = str(Organization.objects.get(slug="nomad-lab").pk)
        with TemporaryDirectory() as slot, override_settings(LOCAL=False, AXON_FIXTURES=False,
                                                             AXON_INVENTORY_SNAPSHOT_DIR=slot):
            path = Path(slot)/(tenant_id+".json")
            stamp = timezone.now()
            doc = {"version":1,"tenant_id":tenant_id,"as_of":stamp.isoformat(),"complete":True,
                   "horizon":{"start":day.isoformat(),"end":(day+timedelta(days=40)).isoformat()},
                   "catalog":[{"code":"comfort","capacity":2}],
                   "units":[{"code":"not-public-901","category":"comfort","capacity":2,"in_service":True,
                             "busy":[[start,end]]}]}
            path.write_text(json.dumps(doc),encoding="utf-8")
            real_source = msg(chat,free)
            assert real_source["availability"]["decision"]=="available" and real_source["availability"]["source"]=="pms_snapshot",real_source
            assert real_source["availability"]["data_as_of"]==stamp.isoformat() and "not-public" not in real_source["reply"]
            assert msg(chat,busy)["availability"]["decision"]=="unavailable"
            doc["as_of"]=(stamp-timedelta(minutes=10)).isoformat()
            path.write_text(json.dumps(doc),encoding="utf-8")
            assert msg(chat,free)["availability"]["decision"]=="unknown"
            doc.update(as_of=stamp.isoformat(),tenant_id=str(uuid4()))
            path.write_text(json.dumps(doc),encoding="utf-8")
            assert msg(chat,free)["availability"]["decision"]=="unknown"
        handoff = msg(chat,busy+" С ребёнком.")
        assert handoff["availability"]["decision"]=="handoff" and handoff["mode"]=="waiting",handoff
    print("PASS: stateless site and authenticated guest conversation; half-open occupied/free results, "
          "clarification/follow-up, deduplicated turns, tenant isolation, scoped PMS fixture and stale export, employee handoff, no model.")


if __name__=="__main__":
    from django.db import connections
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,secrets.token_hex(12))
        try:
            verify()
        finally:
            connections.close_all()
