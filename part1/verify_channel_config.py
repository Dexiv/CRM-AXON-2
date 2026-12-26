"""CAS channel settings and greeting: restricted-role HTTP on disposable PostgreSQL only.

No live providers, credentials, or user database. Run as verify_channel_config.py.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import stand
from tools import local


def verify(owner, pin):
    from django.db import connections
    from django.test import Client
    from axon.channels import http
    import channel_greeting

    org = "/api/nomad-lab"
    config = org + "/channels"

    def authenticate(name):
        c = Client(HTTP_HOST="127.0.0.1", enforce_csrf_checks=True)
        token = c.get("/api/csrf").json()["csrf"]
        r = c.post("/api/login", {"username": name, "password": pin},
                   content_type="application/json", HTTP_X_CSRFTOKEN=token)
        assert r.status_code == 200, r.content
        return c, r.json()["csrf"]

    admin, second = authenticate("demo"), authenticate("demo")
    employee, outsider = authenticate("employee"), authenticate("admin2")

    def post(who, url, body):
        return who[0].post(url, body, content_type="application/json", HTTP_X_CSRFTOKEN=who[1])

    def ok(response):
        assert response.status_code == 200, response.content
        return response.json()

    def conflict(response, code):
        assert response.status_code == 409 and response.json().get("error") == code, response.content

    def count(topic, key, value):
        with local.connect(owner) as db:
            return db.execute("SELECT count(*) FROM axon_audit WHERE topic=%s AND payload->>%s=%s",
                              [topic, key, value]).fetchone()[0]

    def race(url, a, b):
        barrier = Barrier(2)
        def job(who, payload):
            try:
                barrier.wait(timeout=8)
                r = post(who, url, payload)
                return r.status_code, r.json()
            finally:
                connections.close_all()
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(job, admin, a)
            second_out = pool.submit(job, second, b)
            return first.result(timeout=15), second_out.result(timeout=15)

    with patch.object(http, "setting", return_value=""):
        created = ok(post(admin, config, {"provider": "telegram", "account": "12349001", "profile": "hotel"}))
        sibling = ok(post(admin, config, {"provider": "telegram", "account": "12349002", "profile": "sport"}))
        cid = created["id"]
        url = config + "/" + cid
        greeting = org + "/part1/channels/" + cid + "/greeting"

        def current(who=admin):
            return next(c for c in ok(who[0].get(config))["channels"] if c["id"] == cid)

        def g(who=admin):
            return ok(who[0].get(greeting))

        r1 = current()
        assert isinstance(r1.get("revision"), str) and len(r1["revision"]) == 64, "Missing config revision"
        assert created["revision"] == r1["revision"] == current(second)["revision"]
        greeting_first = g()
        # Old audit rows pre-date sequences; newest legacy row remains readable.
        sibling_greeting=org+"/part1/channels/"+sibling["id"]+"/greeting"
        with local.connect(owner) as db:
            tenant=db.execute("SELECT tenant_id FROM axon_channel WHERE id=%s",[sibling["id"]]).fetchone()[0]
            for stamp,body in (("2020-01-01T00:00:00Z","Legacy A"),("2021-01-01T00:00:00Z","Legacy B")):
                db.execute("INSERT INTO axon_audit(id,tenant_id,actor_id,topic,payload,created_at) VALUES (%s,%s,NULL,%s,%s::jsonb,%s)",
                           [uuid4(),tenant,channel_greeting.TOPIC,json.dumps({"channel":sibling["id"],"text":body}),stamp])
        legacy=ok(admin[0].get(sibling_greeting))
        assert legacy["text"]=="Legacy B"
        changed_legacy=ok(post(admin,sibling_greeting,{"text":"New version after legacy history","expected_revision":legacy["revision"]}))
        assert changed_legacy["text"]=="New version after legacy history"
        conflict(post(admin,sibling_greeting,{"text":"Stale legacy edit","expected_revision":legacy["revision"]}),"stale_channel_greeting")
        assert greeting_first["revision"] != r1["revision"] and greeting_first["default"]
        assert greeting_first["revision"] == g(second)["revision"]
        for who in (employee, outsider):
            assert who[0].get(config).status_code == who[0].get(greeting).status_code == 403
            assert post(who, url, {"enabled": False, "expected_revision": r1["revision"]}).status_code == 403
            assert post(who, greeting, {"text": "Synthetic", "expected_revision": greeting_first["revision"]}).status_code == 403
        assert post(admin, "/api/steppe-hostel/channels/" + cid, {"enabled": False, "expected_revision": r1["revision"]}).status_code in (403, 404)
        for invalid in (None, 0, {}, "", "a"*63, "z"*64):
            assert post(admin, url, {"enabled": False, "expected_revision": invalid}).status_code == 400
            assert post(admin, greeting, {"text": "Synthetic", "expected_revision": invalid}).status_code == 400
        conflict(post(admin, url, {"enabled": False, "expected_revision": sibling["revision"]}), "stale_channel_config")
        conflict(post(admin, url, {"enabled": False, "expected_revision": greeting_first["revision"]}), "stale_channel_config")
        conflict(post(admin, greeting, {"text": "Synthetic", "expected_revision": r1["revision"]}), "stale_channel_greeting")
        assert current() == r1 and g() == greeting_first
        assert count("channel.enabled", "id", cid) == count(channel_greeting.TOPIC, "channel", cid) == 0

        # A second admin in same organization needs its own observed token.
        with local.connect(owner) as db:
            db.execute("""INSERT INTO axon_membership(id,tenant_id,user_id,role,enabled)
                          SELECT %s,o.id,u.id,'admin',true FROM axon_organization o,auth_user u
                          WHERE o.slug='nomad-lab' AND u.username='admin2'""", [uuid4()])
        independent = current(outsider)
        assert independent["revision"] != r1["revision"]
        conflict(post(outsider, url, {"enabled": False, "expected_revision": r1["revision"]}), "stale_channel_config")
        conflict(post(outsider, greeting, {"text": "Synthetic", "expected_revision": greeting_first["revision"]}), "stale_channel_greeting")

        # Admin in both organizations still cannot address a foreign channel row.
        assert post(outsider, "/api/steppe-hostel/channels/"+cid, {"enabled":False,"expected_revision":independent["revision"]}).status_code==404
        assert post(outsider, "/api/steppe-hostel/part1/channels/"+cid+"/greeting", {"text":"Foreign","expected_revision":g(outsider)["revision"]}).status_code==404
        # Both contracts race against the exact same revision (one save, one 409).
        out = race(url, {"enabled": False, "review_topics": True, "expected_revision": r1["revision"]},
                   {"enabled": False, "collect_seconds": 4, "expected_revision": r1["revision"]})
        assert sorted(x[0] for x in out) == [200, 409], out
        winner = next(x[1] for x in out if x[0] == 200)
        assert winner == current() and next(x[1] for x in out if x[0] == 409) == {"error": "stale_channel_config"}
        assert count("channel.enabled", "id", cid) == 1
        # Legacy API accepted and still advances the revision, including a no-op.
        next1 = ok(post(admin, url, {"enabled": False}))
        assert next1["revision"] != winner["revision"]
        conflict(post(admin, url, {"enabled": False, "expected_revision": winner["revision"]}), "stale_channel_config")
        assert count("channel.enabled", "id", cid) == 2

        # Direct stand/operator DB change, then ABA returning to original value.
        with local.connect(owner) as db:
            db.execute("UPDATE axon_channel SET collect_seconds=mod(collect_seconds+1,6) WHERE id=%s", [cid])
            db.execute("UPDATE axon_channel SET collect_seconds=%s WHERE id=%s", [next1["collect_seconds"], cid])
        aba = current()
        assert aba["collect_seconds"] == next1["collect_seconds"] and aba["revision"] != next1["revision"]
        conflict(post(admin, url, {"enabled": False, "expected_revision": next1["revision"]}), "stale_channel_config")
        # Credentials and audit validation failures must leave token and audit unchanged.
        assert post(admin, url, {"enabled": True, "expected_revision": aba["revision"]}).status_code == 400
        with patch.object(http, "_audit_settings", side_effect=ValueError("synthetic audit failure")):
            assert post(admin, url, {"enabled": False, "collect_seconds": 1, "expected_revision": aba["revision"]}).status_code == 400
        assert current() == aba and count("channel.enabled", "id", cid) == 2

        first = g()
        assert first["revision"] == greeting_first["revision"]  # independent config vs greeting scopes
        replies = race(greeting, {"text": "Synthetic greeting A", "expected_revision": first["revision"]},
                       {"text": "Synthetic greeting B", "expected_revision": first["revision"]})
        assert sorted(x[0] for x in replies) == [200, 409], replies
        winner = next(x[1] for x in replies if x[0] == 200)
        assert winner == g() and next(x[1] for x in replies if x[0] == 409) == {"error": "stale_channel_greeting"}
        assert count(channel_greeting.TOPIC, "channel", cid) == 1
        conflict(post(admin, greeting, {"text": "Stale greeting", "expected_revision": first["revision"]}), "stale_channel_greeting")
        conflict(post(admin, greeting, {"text": winner["text"], "expected_revision": winner["revision"]}), "greeting_unchanged")
        # Legacy writes still advance, including same-timestamp versions.
        from datetime import datetime, timezone
        with patch("django.utils.timezone.now", return_value=datetime(2020, 1, 1, tzinfo=timezone.utc)):
            old = ok(post(admin, greeting, {"text": "Second synthetic greeting"}))
            third = ok(post(admin, greeting, {"text": winner["text"], "expected_revision": old["revision"]}))
            assert old["text"] == "Second synthetic greeting"
            assert third["text"] == winner["text"] and third["revision"] != winner["revision"]
        assert g() == third and count(channel_greeting.TOPIC, "channel", cid) == 3
        conflict(post(admin, greeting, {"text": "Old stale greeting", "expected_revision": winner["revision"]}), "stale_channel_greeting")
        assert current() == aba
    print("PASS channel config + greeting CAS: scope/role/tenant, atomic races, rollback, legacy and ABA")


if __name__ == "__main__":
    import secrets
    from django.db import connections
    pin = secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        try:
            stand.initialize(owner, pin)
            verify(owner, pin)
        finally:
            connections.close_all()
