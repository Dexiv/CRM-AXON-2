"""User's exact Dec 29–Jan 2, 4 adults, Double, no children: no live Gemini or booking."""
from datetime import date
from unittest.mock import patch
from uuid import uuid4
import secrets

import stand
from tools import local


def verify():
    from django.test import Client
    from django.utils import timezone
    from axon.workflow import Pending
    from axon.models import Case,Offer,Operation
    from axon.channels.http import scope
    from django.db import transaction
    base="/api/nomad-lab"
    visitor=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
    csrf=visitor.get("/api/csrf").json()["csrf"]
    def post(path,data,**headers):
        return visitor.post(base+path,data,content_type="application/json",HTTP_X_CSRFTOKEN=csrf,**headers)
    def open_guest():
        r=post("/chats",{"profile":"hotel","opening_key":secrets.token_hex(32)})
        assert r.status_code==200,r.status_code
        return r.json()
    def command(chat,data):
        r=post("/chats/"+chat["id"],{**data,"case_id":chat["case_id"],"event_id":str(uuid4())},
               HTTP_X_CHAT_TOKEN=chat["token"])
        assert r.status_code==200,(r.status_code,r.content[:300])
        return r.json()
    first,last="2026-12-29","2027-01-02"
    if timezone.localdate()>date.fromisoformat(first):
        print("SKIP date-specific live-stand scenario: requested Dec 2026 dates are past; frozen policy tests remain.")
        return
    q={"arrival":first,"departure":last,"guests":4,"category":"standard_double","adults_only":True,"rate_preference":"standard"}
    with patch.object(Pending,"resolve",side_effect=AssertionError("package question must stay grounded")):
        chat=open_guest()
        form={"check_in":first,"check_out":last,"rooms":1,"adults":4,"children_ages":"none","category":"Double"}
        quote=command(chat,{"action":"quote","fields":form})
        assert quote.get("offer") is None,(quote.get("reason"),quote.get("mode"))
        assert quote.get("mode")=="auto",quote.get("mode")
        # Existing production quote fields are retained even if calculation fails.
        history=visitor.get(base+"/chats/"+chat["id"],{"case_id":chat["case_id"]},HTTP_X_CHAT_TOKEN=chat["token"]).json()
        assert all(history["fields"][k]==v for k,v in form.items()),history["fields"]
        follow=command(chat,{"action":"message","text":"А если я хочу на эти же даты, но без этого пакета?"})
        assert follow["mode"]=="auto"
        detail=follow["availability"]["details"]
        assert all(detail[k]==v for k,v in q.items()),detail
        assert detail["package_policy"]=="mandatory" and detail["package_source"]=="local_demo",detail
        assert detail["availability_reason"]=="capacity" and not detail["price_scope"]=="local_demo",detail
        assert "4" in follow["reply"] and "2" in follow["reply"] and "реальном отеле не подтверждена" in follow["reply"]
        assert all(a["arrival"]==first and a["departure"]==last and a["guests"]==4 for a in detail["alternatives"])
        assert all(not row["options"] for row in detail["quotes"])
        for locale,text in (("en","Can I stay without the package?"),("ky","Пакетсиз болобу?")):
            initial=post("/part1/availability/ask",{"profile":"hotel","query":q,"language":locale}).json()
            r=post("/part1/availability/ask",{"profile":"hotel","text":text,"language":locale,
                                "context_token":initial["context_token"]}).json()
            assert all(r["details"][k]==v for k,v in q.items()),r
            assert r["details"]["availability_reason"]=="capacity" and r["details"]["package_policy"]=="mandatory"
        with transaction.atomic():
            tenant=scope("nomad-lab")
            retained=Case.objects.get(tenant=tenant,pk=chat["case_id"]).focus["stay_rate_preference"]
            assert retained=={"value":"standard","stay":{k:q[k] for k in ("arrival","departure","guests","category")}},retained
        # The user may explicitly withdraw that preference, but an inquiry never clears it.
        reset=command(chat,{"action":"message","text":"Любой тариф"})
        assert reset["mode"]=="auto" and reset["availability"]["rate_preference"]=="any",reset
        with transaction.atomic():
            tenant=scope("nomad-lab")
            assert "stay_rate_preference" not in Case.objects.get(tenant=tenant,pk=chat["case_id"]).focus
        # Explicit staff option remains separate: no automatic state transition from a query.
        with transaction.atomic():
            tenant=scope("nomad-lab")
            assert not Offer.objects.filter(tenant=tenant).exists()
            assert not Operation.objects.filter(tenant=tenant,kind__in=("reserve","manual_confirm")).exists()
    print("PASS: exact user case (Dec 29–Jan 2, 4 adults Double, no children), failed quote → same scoped chat without package; verified demo rule, capacity, same-date alternatives, RU/EN/KY, no model/offer/booking.")


if __name__=="__main__":
    from django.db import connections
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,secrets.token_hex(12))
        try:
            verify()
        finally:
            connections.close_all()
