"""Offline acceptance using production settings, two synthetic tenants and a temporary PG.

No production credentials, public endpoints, real PMS or LLM are accessed. The
source file is generated inside a temporary folder, not fetched from an external service.
From part1/: uv run --no-project --python 3.12 --with-requirements ../requirements.txt python -B verify_snapshot_deployment.py
"""
from datetime import datetime, timedelta, timezone as dt_timezone
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from uuid import uuid4

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEPLOY = HERE / "deploy"
sys.path.insert(0, str(ROOT))
from tools import local


def production(env, data):
    env = {k: v for k, v in env.items() if not k.startswith(("LAB_", "AXON_OPENAI_", "OPENAI_", "GOOGLE_", "GEMINI_"))}
    return {**env, "AXON_LOCAL": "0", "AXON_SIMULATOR": "0", "AXON_FIXTURES": "0",
            "AXON_HOSTS": "axon.example.invalid", "AXON_CSRF_ORIGINS": "https://axon.example.invalid",
            "DJANGO_SETTINGS_MODULE": "prod_settings", "AXON_INVENTORY_SNAPSHOT_DIR": str(data),
            "PYTHONPATH": os.pathsep.join(map(str, (ROOT, HERE, DEPLOY))), "PYTHONDONTWRITEBYTECODE": "1"}


def child():
    import django
    django.setup()
    from django.conf import settings
    from django.test import Client
    from django.utils import timezone
    from unittest.mock import patch
    from axon.models import Organization
    from axon.workflow import Pending
    from ops import check_runtime
    check_runtime(dict(os.environ))
    assert settings.AXON_GUEST_AVAILABILITY and not settings.LOCAL and not settings.AXON_FIXTURES
    owner_id = Organization.objects.get(slug="integration-hotel-a").pk
    base = "/api/integration-hotel-a"
    other = "/api/integration-hotel-b"
    def client(name=None):
        c = Client(HTTP_HOST="axon.example.invalid", HTTP_ORIGIN="https://axon.example.invalid", enforce_csrf_checks=True)
        token = c.get("/api/csrf", secure=True).json()["csrf"]
        def post(path, body, **headers):
            return c.post(path, body, secure=True, content_type="application/json", HTTP_X_CSRFTOKEN=token, **headers)
        if name:
            reply = post("/api/login", {"username": name, "password": os.environ["SYNTHETIC_PIN"]})
            assert reply.status_code == 200
            token = reply.json()["csrf"]
        return c, post

    guest, send = client()
    staff, operate = client("operator_a")
    today = timezone.localdate()
    first, last = [(today + timedelta(days=n)).isoformat() for n in (2, 4)]
    q = {"arrival": first, "departure": last, "guests": 2, "category": "comfort"}
    feature = base + "/part1/inventory"
    def staffread(**extra):
        res = staff.get(feature, {**q, **extra}, secure=True); assert res.status_code == 200, res.content[:250]
        return res.json()
    def new_guest(slug):
        r = send(slug+"/chats", {"profile":"hotel", "opening_key":secrets.token_hex(32)})
        assert r.status_code == 200, r.content[:250]
        return r.json()
    def ask(slug, text=None):
        chat = new_guest(slug)
        r = send(slug + "/chats/" + chat["id"], {"action":"message", "text": text or f"Есть ли Comfort с {first} по {last} для 2 гостей?",
                 "case_id":chat["case_id"],"event_id":str(uuid4())}, HTTP_X_CHAT_TOKEN=chat["token"])
        assert r.status_code == 200, r.content[:250]
        return r.json()
    assert staff.get("/_health/live", secure=True).json() == {"status":"live"}
    assert staff.get("/_health/ready", secure=True).json() == {"status":"ready"}
    assert not staffread()["can_manage"] and staffread()["status"] == "unknown"
    assert guest.get(feature, q, secure=True).status_code == 403
    feed = Path(settings.AXON_INVENTORY_SNAPSHOT_DIR) / (str(owner_id)+".json")
    age = datetime.now(dt_timezone.utc)
    sample = {"version":1, "tenant_id":str(owner_id), "as_of":age.isoformat(), "complete":True,
              "horizon":{"start":today.isoformat(), "end":(today+timedelta(days=30)).isoformat()},
              "catalog":[{"code":"comfort","capacity":2}],
              "units":[{"code":"U1","category":"comfort","capacity":2,"in_service":True,"busy":[]}]}
    def publish(d):
        tmp = feed.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, feed)
    with patch.object(Pending, "resolve", side_effect=AssertionError("unexpected model call")):
        assert ask(base)["availability"]["decision"] == "unknown"
        publish(sample)
        seen = staffread()
        assert (seen["source"], seen["status"], seen["can_manage"], seen["data_as_of"]) == (
            "pms_snapshot", "available", False, age.isoformat()), seen
        reply = ask(base)
        assert reply["availability"]["decision"] == "available" and "снимку" in reply["reply"] and "не бронь" in reply["reply"], reply
        # Production source has stock only. Neither staff nor guest may borrow
        # a synthetic price, even with the composition explicitly specified.
        priced=staffread(options="1",adults_only="1")
        assert priced["price_scope"]=="none" and priced["quotes"] and all(x["status"]!="priced" for x in priced["quotes"]),priced
        guest_quote=ask(base,f"Есть ли Comfort с {first} по {last} для 2 взрослых?")["availability"]
        assert guest_quote["decision"]=="available" and guest_quote["source"]=="pms_snapshot",guest_quote
        assert all(x["status"]!="priced" for x in guest_quote["details"]["quotes"]),guest_quote
        assert ask(other)["availability"]["decision"] == "unknown"
        assert staff.get(other+"/part1/inventory",q,secure=True).status_code == 403
        assert operate(feature+"/holds", {**q, "action":"hold", "request_id":str(uuid4())}).status_code == 409
        sample["units"][0]["busy"] = [[first,last]]
        publish(sample)
        assert staffread()["status"] == "unavailable"
        assert ask(base)["availability"]["decision"] == "unavailable"
        sample["catalog"].append({"code":"family","capacity":4})
        sample["units"].append({"code":"supplier-private-2","category":"family","capacity":4,"in_service":True,"busy":[]})
        publish(sample)
        alternatives=staffread(options="1",adults_only="1")["alternatives"]
        assert len(alternatives)==1 and alternatives[0]["category"]=="family" and alternatives[0]["quote"]["status"]=="unknown",alternatives
        guest_alt=ask(base,f"Есть ли Comfort с {first} по {last} для 2 взрослых?")["availability"]
        assert guest_alt["decision"]=="unavailable" and guest_alt["details"]["alternatives"][0]["category"]=="family",guest_alt
        assert guest_alt["details"]["alternatives"][0]["quote"]["status"]=="unknown" and "supplier-private-2" not in json.dumps(guest_alt),guest_alt
        publish({**sample, "as_of": (age-timedelta(minutes=7)).isoformat()})
        assert staffread()["reason"] == "source_stale"
        assert ask(base)["availability"]["decision"] == "unknown"
        publish({**sample, "tenant_id": str(uuid4())})
        assert staffread()["reason"] == "source_invalid"
    print("PASS: production settings, real migrations/role, two test organizations, internal probes, "
          "fresh/busy/stale/foreign/missing snapshot, alternative without borrowed price, read-only staff and grounded guest replies, no external calls.")


def main():
    with tempfile.TemporaryDirectory(prefix="axon-test-pms-") as d, local.cluster(local.WIN_BIN) as owner:
        root = Path(d)
        env = production(owner, root)
        subprocess.run([sys.executable, "-B", str(ROOT/"manage.py"), "migrate", "--noinput", "--verbosity=0"],
                       env=env, cwd=ROOT, check=True)
        subprocess.run([sys.executable, "-B", str(ROOT/"manage.py"), "check"], env=env, cwd=ROOT, check=True)
        pin = secrets.token_hex(12)
        for k in ("a","b"):
            bootstrap = dict(env, BOOTSTRAP_ORG_SLUG="integration-hotel-"+k, BOOTSTRAP_ORG_NAME="Synthetic test "+k,
                             BOOTSTRAP_ADMIN="operator_"+k, BOOTSTRAP_ADMIN_PASSWORD=pin, BOOTSTRAP_PROFILES="hotel")
            subprocess.run([sys.executable, "-B", str(DEPLOY/"bootstrap_org.py")], env=bootstrap, cwd=ROOT, check=True)
        runtime = production(local.runtime_role(owner), root)
        subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--check-runtime"],
                       env=dict(runtime, SYNTHETIC_PIN=pin), cwd=HERE, check=True)


if __name__ == "__main__":
    child() if "--check-runtime" in sys.argv else main()
