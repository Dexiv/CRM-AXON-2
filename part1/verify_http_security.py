"""Production-settings and restricted runtime-role HTTP security, disposable PG only.

No public service, real user credential, provider token, PMS, or external model.
"""
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from datetime import timedelta
from uuid import uuid4

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
DEPLOY=HERE/"deploy"
sys.path.insert(0,str(ROOT))
from tools import local
from verify_snapshot_deployment import production


def child():
    import django
    django.setup()
    from django.conf import settings
    from django.db import connection,transaction
    from django.test import Client
    from django.utils import timezone
    from unittest.mock import patch
    from types import SimpleNamespace
    from axon.models import Organization
    from axon.workflow import Pending
    from ops import check_runtime
    check_runtime(dict(os.environ)) # does not print passwords
    assert settings.AXON_REQUIRE_BROWSER_BOUND_GUEST and settings.CSRF_COOKIE_HTTPONLY
    assert settings.SESSION_COOKIE_AGE==43200 and settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
    host="axon.example.invalid"
    base="/api/security-a"
    second="/api/security-b"
    def client():
        c=Client(HTTP_HOST=host,HTTP_ORIGIN="https://"+host,enforce_csrf_checks=True)
        r=c.get("/api/csrf",secure=True)
        assert r.status_code==200 and "no-store" in r.headers["Cache-Control"]
        cookie=r.cookies[settings.CSRF_COOKIE_NAME]
        assert cookie["secure"] and cookie["httponly"] and cookie["samesite"]=="Lax"
        return c,r.json()["csrf"]
    def post(c,csrf,path,body,**kw):
        return c.post(path,body,secure=True,content_type="application/json",HTTP_X_CSRFTOKEN=csrf,**kw)
    # HTTPS/Host behavior at the application boundary; actual external TLS
    # termination is a deployment responsibility, not simulated here.
    insecure=Client(HTTP_HOST=host).get("/api/csrf")
    assert insecure.status_code==301 and insecure.headers["Location"]=="https://"+host+"/api/csrf"
    evil=Client(HTTP_HOST="unlisted.invalid").get("/api/csrf",secure=True)
    assert evil.status_code==400 and b"unlisted.invalid" not in evil.content
    staff,old=client()
    signed=post(staff,old,"/api/login",{"username":"security_operator_a","password":os.environ["SYNTHETIC_PIN"]})
    assert signed.status_code==200
    session=signed.cookies[settings.SESSION_COOKIE_NAME]
    assert session["secure"] and session["httponly"] and session["samesite"]=="Lax" and int(session["max-age"])==43200
    fresh=signed.json()["csrf"]
    assert fresh!=old
    assert staff.get(base+"/part1/me",secure=True).status_code==200
    assert staff.get(second+"/part1/me",secure=True).status_code==403
    mixed=staff.get("/api/part1/memberships",secure=True,HTTP_X_CHAT_TOKEN="synthetic-guest-header")
    assert mixed.status_code==403 and mixed.json()=={"error":"denied"}
    assert staff.get(base+"/profiles/hotel",secure=True,HTTP_X_CHAT_TOKEN="synthetic-guest-header").status_code==403
    invalid=post(staff,fresh,"/api/logout",{},HTTP_ORIGIN="https://unlisted.invalid")
    assert invalid.status_code==403 and invalid.json()=={"error":"csrf_failed"} and "no-store" in invalid.headers["Cache-Control"]
    old_csrf=post(staff,old,"/api/logout",{})
    assert old_csrf.status_code==403 and old_csrf.json()=={"error":"csrf_failed"}
    assert staff.get(base+"/part1/me",secure=True).status_code==200
    guest,csrf=client()
    outsider,foreign_csrf=client()
    assert post(guest,csrf,base+"/chats",{"profile":"hotel"}).status_code==400
    opening=secrets.token_hex(32)
    started=post(guest,csrf,base+"/chats",{"profile":"hotel","opening_key":opening})
    assert started.status_code==200
    chat=started.json();uri=base+"/chats/"+chat["id"];hdr={"HTTP_X_CHAT_TOKEN":chat["token"]}
    assert guest.get(uri,secure=True,**hdr).status_code==200
    assert outsider.get(uri,secure=True,**hdr).status_code==403
    assert guest.get(second+"/chats/"+chat["id"],secure=True,**hdr).status_code==403
    # Production source is absent; explicit inventory QA uses no model.
    first=timezone.localdate()+timedelta(days=2);last=first+timedelta(days=2)
    body={"action":"message","case_id":chat["case_id"],"event_id":str(uuid4()),
          "text":f"Есть ли Comfort с {first.isoformat()} по {last.isoformat()} для 2 гостей?"}
    with patch.object(Pending,"resolve",side_effect=AssertionError("unexpected model call")):
        assert post(outsider,foreign_csrf,uri,body,**hdr).status_code==403
        reply=post(guest,csrf,uri,body,**hdr)
    assert reply.status_code==200 and reply.json()["availability"]["decision"]=="unknown"
    handed=post(guest,csrf,uri,{"action":"handoff","case_id":chat["case_id"],"event_id":str(uuid4())},**hdr)
    assert handed.status_code==200 and handed.json()["mode"]=="waiting"
    assert post(outsider,foreign_csrf,uri+"/draft-access",{"action":"end_session","opening_key":opening},**hdr).status_code==403
    ended=post(guest,csrf,uri+"/draft-access",{"action":"end_session","opening_key":opening},**hdr)
    assert ended.status_code==200 and ended.json()["new_chat_required"]
    assert guest.get(uri,secure=True,**hdr).status_code==403
    # The exact runtime connection exits each endpoint's transaction-local RLS scope.
    tenant=Organization.objects.get(slug="security-a")
    other=Organization.objects.get(slug="security-b")
    with connection.cursor() as c:
        c.execute("SELECT count(*) FROM axon_conversation")
        assert c.fetchone()[0]==0
    with transaction.atomic(),connection.cursor() as c:
        c.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(tenant.pk)])
        c.execute("SELECT count(*) FROM axon_conversation WHERE tenant_id=%s",[str(tenant.pk)])
        assert c.fetchone()[0]==1
        c.execute("SELECT count(*) FROM axon_conversation WHERE tenant_id=%s",[str(other.pk)])
        assert c.fetchone()[0]==0
    with connection.cursor() as c:
        c.execute("SELECT count(*) FROM axon_conversation")
        assert c.fetchone()[0]==0
    # Cache outage returns only a stable code, never the underlying exception.
    guard=SimpleNamespace(add=lambda *a,**kw: (_ for _ in ()).throw(RuntimeError("synthetic-private-detail")))
    with patch("axon.http_security.caches",{"http_guard":guard}):
        unavailable=post(outsider,foreign_csrf,"/api/login",{"username":"synthetic","password":"synthetic"})
        assert unavailable.status_code==503 and unavailable.json()=={"error":"security_unavailable"}
        assert unavailable.headers["Retry-After"]=="60"
    logout=post(staff,fresh,"/api/logout",{})
    assert logout.status_code==200 and staff.get(base+"/part1/me",secure=True).status_code==403
    print("PASS: production settings, HTTPS cookie flags/12h lifetime, host/origin/CSRF checks, rotated token, mixed principal, strict guest browser/read/handoff/end, restricted RLS scope and 503 fail-closed; no external calls")


def main():
    with tempfile.TemporaryDirectory(prefix="axon-http-security-") as d,local.cluster(local.WIN_BIN) as owner:
        env=production(owner,Path(d))
        # Only these synthetic config variants are created. Capture diagnostics
        # without dumping environment or secrets.
        invalid=[{"AXON_HOSTS":"*"},{"AXON_CSRF_ORIGINS":"http://axon.example.invalid"},{"AXON_SECRET_KEY":""},{"AXON_SECRET_KEY":"x"*64}]
        for overrides in invalid:
            result=subprocess.run([sys.executable,"-B",str(ROOT/"manage.py"),"check"],env={**env,**overrides},cwd=ROOT,
                                  capture_output=True,timeout=40)
            assert result.returncode!=0
        subprocess.run([sys.executable,"-B",str(ROOT/"manage.py"),"migrate","--noinput","--verbosity=0"],env=env,cwd=ROOT,check=True)
        pin=secrets.token_hex(12)
        for suffix in ("a","b"):
            bootstrap=dict(env,BOOTSTRAP_ORG_SLUG="security-"+suffix,BOOTSTRAP_ORG_NAME="Synthetic security "+suffix,
                           BOOTSTRAP_ADMIN="security_operator_"+suffix,BOOTSTRAP_ADMIN_PASSWORD=pin,BOOTSTRAP_PROFILES="hotel")
            subprocess.run([sys.executable,"-B",str(DEPLOY/"bootstrap_org.py")],env=bootstrap,cwd=ROOT,check=True)
        runtime=production(local.runtime_role(owner),Path(d))
        subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),"--child"],env=dict(runtime,SYNTHETIC_PIN=pin),cwd=HERE,check=True)


if __name__=="__main__":
    child() if "--child" in sys.argv else main()
