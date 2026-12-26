"""Independent stage-3 acceptance, using real restricted-role Django endpoints.

Run from part1 with uv and requirements. No external model, supplier, messaging
or real reservations. The stand seeds the published synthetic hotel profile.
"""
from datetime import date, timedelta
from decimal import Decimal
import secrets
from unittest.mock import patch
from uuid import uuid4

import stand
from tools import local


def verify():
    from django.test import Client
    from django.utils import timezone
    from axon.workflow import Pending
    from nomad_guide import REVIEWED
    base = "/api/nomad-lab"
    path = base + "/part1/availability/ask"

    def visitor():
        c = Client(HTTP_HOST="127.0.0.1", enforce_csrf_checks=True)
        token = c.get("/api/csrf").json()["csrf"]
        def post(url, body, **headers):
            return c.post(url, body, content_type="application/json", HTTP_X_CSRFTOKEN=token, **headers)
        return c, post

    c, post = visitor()
    other_browser, other_post = visitor()
    today = timezone.localdate()
    first, last = [(today + timedelta(days=n)).isoformat() for n in (11, 13)]
    full = ((today+timedelta(days=1)).isoformat(), (today+timedelta(days=5)).isoformat())
    query = {"arrival": first, "departure": last, "guests": 2,
             "category": "standard_twin", "adults_only": True, "nearby": False}

    def ok(body):
        r = post(path, {"profile": "hotel", **body})
        assert r.status_code == 200, (r.status_code, r.content[:500])
        return r.json()

    def quote(body):
        result = ok(body)
        assert result["decision"] == "available" and result["source"] == "local_demo", result
        details = result["details"]
        assert tuple(details[k] for k in ("arrival", "departure", "guests")) == (first, last, 2), details
        row = next(q for q in details["quotes"] if q["category"] == "standard_twin")
        assert row["status"] == "priced" and row["currency"] == "KGS" and row["nights"] == 2, row
        assert any(Decimal(o["total"]) == Decimal("10000.00") and o["basis"] == "nightly"
                   and o["nightly_amount"] == "5000.00" for o in row["options"]), row
        return result

    with patch.object(Pending, "resolve", side_effect=AssertionError("unexpected model transport")):
        for language in ("ru","ky","en"):
            quote({"query": query, "language": language})
        no_composition = ok({"query": {**query, "adults_only": False}})
        assert all(q["status"] != "priced" for q in no_composition["details"]["quotes"]), no_composition
        alternative = ok({"query": {**query, "arrival": full[0], "departure": full[1]}})
        assert alternative["decision"] == "unavailable", alternative
        same = alternative["details"]["alternatives"]
        assert same and all(a["kind"] == "category" and (a["arrival"],a["departure"],a["guests"]) == (*full,2)
                            and a["category"] != "standard_twin" for a in same), same
        flexible = ok({"query": {**query, "arrival": full[0], "departure": full[1], "nearby": True}})
        moved = [a for a in flexible["details"]["alternatives"] if a["kind"] == "dates"]
        assert moved and all(a["category"] == "standard_twin" and a["guests"] == 2
                  and date.fromisoformat(a["departure"]) - date.fromisoformat(a["arrival"]) == timedelta(days=4)
                  and 0 < abs((date.fromisoformat(a["arrival"]) - date.fromisoformat(full[0])).days) <= 3
                  for a in moved), moved

        ask = ok({"text": "Is a room available?", "language": "en"})
        assert ask["decision"] == "clarify" and ask.get("context_token"), ask
        token = ask["context_token"]
        # Reuse of signed slot context across browsers or an edited token is never accepted.
        body = {"profile": "hotel", "text": "Standard Twin", "language": "en", "context_token": token}
        assert other_post(path,body).status_code in (400,403)
        assert post(path,{**body,"context_token": token+"tamper"}).status_code == 400
        assert post(path,{**body,"context_token": {"arrival":first}}).status_code == 400
        assert post(path,{"profile":"hotel","query":{**query,"tenant":"steppe-hostel"} }).status_code == 400
        assert post(path.replace("nomad-lab","steppe-hostel"),{"profile":"hotel","query":query}).status_code == 404
        complete = ok({"text": f"Standard Twin from {first} to {last} for 2 adults", "language":"en",
                       "context_token":token})
        assert complete["decision"]=="available" and complete["source"]=="local_demo", complete

        # Fixed FAQ review date only. Inventory uses today's actual stand dates.
        with patch.object(timezone,"localdate",return_value=date.fromisoformat(REVIEWED)):
            for language,faq,key in (("ru","Когда заезд?","nomad_stay"),
                                     ("en","Where is the hotel?","nomad_arrival_en"),
                                     ("ky","Мейманкана кайда жайгашкан?","nomad_arrival_ky")):
                info = ok({"text":faq,"language":language})
                assert info["decision"]=="information" and info["source"]=="reviewed_faq", info
                assert info["knowledge"]["key"]==key and info.get("details") is None, info
            guest=post(base+"/chats",{"profile":"hotel","opening_key":secrets.token_hex(32)}).json()
            def say(text):
                r=post(base+"/chats/"+guest["id"],{"action":"message","text":text,"case_id":guest["case_id"],
                       "event_id":str(uuid4())}, HTTP_X_CHAT_TOKEN=guest["token"])
                assert r.status_code==200, (r.status_code,r.content[:500])
                return r.json()
            en=say("Where is the hotel?")
            ky=say("Мейманкана кайда жайгашкан?")
            assert en["knowledge"]["key"]=="nomad_arrival_en" and ky["knowledge"]["key"]=="nomad_arrival_ky",(en,ky)
        handoff = say(f"Есть ли Comfort с {first} по {last} для 2 гостей? С ребёнком.")
        assert handoff["mode"]=="waiting" and handoff["availability"]["decision"]=="handoff",handoff
    print("PASS: trilingual typed quote, price arithmetic and unknown composition; preserved dates/occupancy for alternatives, "
          "explicit flexibility, signed slot context isolation, exact FAQ RU/EN/KY and genuine ordinary-chat handoff; no model.")

if __name__ == "__main__":
    from django.db import connections
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner,secrets.token_hex(12))
        try:
            verify()
        finally:
            connections.close_all()
