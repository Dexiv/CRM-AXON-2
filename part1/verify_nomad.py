"""Guest-guide smoke test on the local stand's own disposable PostgreSQL.

Run from part1/: uv run --no-project --python 3.12 --with-requirements
../requirements.txt --with playwright python -B verify_nomad.py

Uses the real HTTP views through Django's test client, CSRF cookies, a synthetic
guest and the restricted runtime role. Model classification uses the same
in-process fixture as the web-chat smoke, never a live provider or .env file.
"""
from datetime import date
import os
import secrets
from unittest.mock import patch
from uuid import uuid4

import stand
from nomad_guide import REVIEWED, TOPICS
from tools import local


def check_guest():
    from axon.models import Organization
    from django.test import Client
    from django.utils import timezone
    from verify_p6 import ModelOnly

    client = Client(HTTP_HOST="127.0.0.1", enforce_csrf_checks=True)
    base = "/api/nomad-lab"
    hotel = base + "/part1/web-chat?profile=hotel"
    plain = client.get(hotel)
    assert plain.status_code == 200 and set(plain.json()) == {"text"}
    rich = client.get(hotel + "&include=property").json()
    assert rich["text"] == plain.json()["text"] and rich["property"]["scope"] == "demo"
    assert [s["id"] for s in rich["property"]["sections"]] == [s.id for s in TOPICS]
    for slug, profile in (("steppe-hostel", "hotel"), ("nomad-lab", "sport")):
        url = f"/api/{slug}/part1/web-chat?profile={profile}&include=property"
        assert client.get(url).json()["property"] is None
    # Offline guide-only is exclusive to the Nomad case study. A generic
    # profile without guide content must keep its ordinary local guest thread.
    with patch.dict(os.environ, {"LAB_NO_INTEGRATIONS":"1"}):
        local=client.get(hotel+"&include=property").json()
        assert (local["chatMode"],local["provider"])==("guide-only","offline"),local
        for slug,profile in (("steppe-hostel","hotel"),("nomad-lab","sport")):
            neutral=client.get(f"/api/{slug}/part1/web-chat?profile={profile}&include=property").json()
            assert (neutral["property"],neutral["chatMode"],neutral["provider"])==(None,"normal","unavailable"),neutral
    assert client.get(hotel + "&include=invalid").status_code == 400
    assert client.get("/api/missing/part1/web-chat?profile=hotel&include=property").status_code == 404
    # Selecting a public guide never opened a guest chat. Now exercise the real guest path.
    csrf = client.get("/api/csrf").json()["csrf"]
    headers = {"HTTP_X_CSRFTOKEN": csrf}
    opened = client.post(base + "/chats", {"profile": "hotel", "opening_key": secrets.token_hex(32)},
                         content_type="application/json", **headers)
    assert opened.status_code == 200, opened.status_code
    chat = opened.json()
    # Fix only the FAQ review date so a reproducible smoke remains useful after re-review is due.
    # In model mode even a known FAQ is classified before the stored answer
    # is selected. Stub that network boundary, not the resulting guest response.
    with patch.object(timezone, "localdate", return_value=date.fromisoformat(REVIEWED)), \
            ModelOnly(Organization.objects.get(slug="nomad-lab").pk):
        for topic in TOPICS:
            msg = {"action": "message", "text": topic.questions[0], "event_id": str(uuid4()),
                   "case_id": chat["case_id"]}
            reply = client.post(base + "/chats/" + chat["id"], msg, content_type="application/json",
                                HTTP_X_CHAT_TOKEN=chat["token"], **headers)
            assert reply.status_code == 200, (topic.id, reply.status_code)
            body = reply.json()
            assert body.get("reply") == topic.answer, (topic.id, body.get("reply"))
            assert body["knowledge"] == {"key": topic.entry()["key"], "number": 1}
    print("PASS: original and extended guest API; profiles/tenants stay separate; "
          f"{len(TOPICS)} cited FAQ replies with in-process model transport.")


if __name__ == "__main__":
    from django.db import connections
    # initialize is the same setup used by Start.cmd, without starting its manual integrations.
    with local.cluster(local.WIN_BIN) as owner:
        stand.initialize(owner, secrets.token_hex(12))
        try:
            check_guest()
        finally:
            connections.close_all()
