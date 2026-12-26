"""HTTP principal, browser credential and ingress guard regression on isolated Django DB."""
from secrets import token_hex
from unittest.mock import patch
from uuid import uuid4

from django.core.cache import caches
from django.test import Client, TestCase, override_settings

from .models import Conversation
from .test_api import BASE, command, post
from .test_opening27 import OpeningLab, PATH, browser


@override_settings(AXON_HTTP_GUARDS=False, AXON_REQUIRE_BROWSER_BOUND_GUEST=True)
class PrincipalAndBrowser(OpeningLab, TestCase):
    def test_mixed_guest_header_never_elevates_to_staff(self):
        staff=Client()
        staff.force_login(self.admin.user)
        self.assertEqual(staff.get(BASE+"/profiles/hotel").status_code,200)
        r=staff.get(BASE+"/profiles/hotel",HTTP_X_CHAT_TOKEN="synthetic-guest-header")
        self.assertEqual((r.status_code,r.json()),(403,{"error":"denied"}))

    def test_original_keyed_token_is_not_a_cross_browser_credential(self):
        created=post(self.browser,PATH,self.body).json()
        path=PATH+"/"+created["id"]
        original=self.browser
        original.defaults["HTTP_X_CHAT_TOKEN"]=created["token"]
        other=browser()
        other.defaults["HTTP_X_CHAT_TOKEN"]=created["token"]
        self.assertEqual(original.get(path).status_code,200)
        self.assertEqual(other.get(path).status_code,403)
        self.assertEqual(post(other,path,command("handoff",case_id=created["case_id"])).status_code,403)
        self.assertEqual(original.get(path).json()["mode"],"auto")
        self.assertEqual(post(original,path,command("handoff",case_id=created["case_id"])).status_code,200)
        self.assertEqual(original.get(path).json()["mode"],"waiting")

    def test_strict_mode_rejects_unkeyed_creation_without_rows(self):
        self.assertEqual(post(self.browser,PATH,{"profile":"hotel"}).status_code,400)
        self.assertFalse(Conversation.objects.exists())

    def test_csrf_error_is_generic_json(self):
        r=Client(enforce_csrf_checks=True).post("/api/login",{"username":"literal-test-user","password":"test-only"},
                              content_type="application/json",HTTP_ORIGIN="https://bad.example.invalid")
        self.assertEqual((r.status_code,r.json()),(403,{"error":"csrf_failed"}))
        self.assertNotIn("bad.example.invalid",r.content.decode())
        self.assertIn("no-store",r.headers["Cache-Control"])


@override_settings(AXON_HTTP_GUARDS=True, AXON_HTTP_GUARD_LIMITS={"login_peer":20,"login_account":2,"guest_open":2,"guest_write_peer":20,"guest_write_chat":2,
                                                               "guest_preview":20}, AXON_REQUIRE_BROWSER_BOUND_GUEST=False)
class HTTPQuota(OpeningLab,TestCase):
    def setUp(self):
        super().setUp()
        for alias in ("default","http_guard"):
            if alias in caches.settings:
                caches[alias].clear()
                self.addCleanup(caches[alias].clear)

    def test_login_same_peer_and_account_blocks_before_authenticate(self):
        with patch("axon.views.auth.authenticate",return_value=None) as auth:
            for name in ("synthetic_test","SYNTHETIC_TEST"):
                self.assertEqual(post(self.browser,"/api/login",{"username":name,"password":"test-only"}).status_code,403)
            r=post(self.browser,"/api/login",{"username":"synthetic_test","password":"test-only"})
            self.assertEqual((r.status_code,r.json()),(429,{"error":"rate_limited"}))
            self.assertEqual(r.headers["Retry-After"],"60")
            self.assertEqual(auth.call_count,2)

    def test_guest_open_budget_is_peer_bound_not_header_bound(self):
        for i in range(2):
            response=self.browser.post(PATH,{**self.body,"opening_key":token_hex(32)},content_type="application/json",
                                       HTTP_X_REAL_IP=f"198.51.100.{i+1}",HTTP_X_FORWARDED_FOR=f"192.0.2.{i+1}")
            self.assertEqual(response.status_code,200)
        response=self.browser.post(PATH,{**self.body,"opening_key":token_hex(32)},content_type="application/json",
                                   HTTP_X_REAL_IP="203.0.113.20")
        self.assertEqual((response.status_code,response.json()),(429,{"error":"rate_limited"}))
        self.assertEqual(Conversation.objects.count(),2)

    def test_guest_writes_are_charged_once_but_polls_are_not_charged(self):
        created=post(self.browser,PATH,self.body).json()
        path=PATH+"/"+created["id"]
        self.browser.defaults["HTTP_X_CHAT_TOKEN"]=created["token"]
        # Safe non-model commands only. Successful handoff and invalid command both consume a write slot.
        self.assertEqual(post(self.browser,path,command("handoff",case_id=created["case_id"])).status_code,200)
        self.assertEqual(post(self.browser,path,command("handoff",case_id=created["case_id"])).status_code,409)
        r=post(self.browser,path,command("handoff",case_id=created["case_id"]))
        self.assertEqual((r.status_code,r.json()),(429,{"error":"rate_limited"}))
        for _ in range(3):
            self.assertEqual(self.browser.get(path).status_code,200)

# Explicit production policy configuration tests use only synthetic inputs.
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, RequestFactory
from django.conf import settings
from . import http_security, test_access76
from datetime import datetime,timezone as utc
from types import SimpleNamespace
from .test_api import STAY, accept


@override_settings(AXON_REQUIRE_BROWSER_BOUND_GUEST=True, AXON_HTTP_GUARDS=False)
class StrictDraftAccess(test_access76.DraftAccess):
    """Re-run existing opt-in/expiry/revocation/lineage contract in strict mode."""


@override_settings(AXON_FIXTURES=True, AXON_REQUIRE_BROWSER_BOUND_GUEST=True, AXON_HTTP_GUARDS=False)
class StrictConsent(OpeningLab,TestCase):
    def test_quote_accept_cancel_and_end_session_require_original_browser(self):
        clock=datetime(2026,12,13,10,tzinfo=utc.utc)
        with patch("django.utils.timezone.now",return_value=clock),patch("django.core.signing.time",SimpleNamespace(time=lambda:clock.timestamp())):
            created=post(self.browser,PATH,self.body).json();path=PATH+"/"+created["id"]
            self.browser.defaults["HTTP_X_CHAT_TOKEN"]=created["token"]
            other=browser();other.defaults["HTTP_X_CHAT_TOKEN"]=created["token"]
            quote=command("quote",case_id=created["case_id"],fields=STAY)
            self.assertEqual(post(other,path,quote).status_code,403)
            issued=post(self.browser,path,quote)
            self.assertEqual(issued.status_code,200,issued.content)
            offer=issued.json()["offer"]
            consent={**accept(offer),"case_id":created["case_id"]}
            self.assertEqual(post(other,path,consent).status_code,403)
            accepted=post(self.browser,path,consent)
            self.assertEqual(accepted.status_code,200,accepted.content)
            self.assertEqual(accepted.json()["stage"],"requested")
            cancellation=command("request_cancel",case_id=created["case_id"],offer_id=offer["id"],expected_revision=0)
            self.assertEqual(post(other,path,cancellation).status_code,403)
            self.assertEqual(post(self.browser,path,cancellation).status_code,200)
            self.assertEqual(other.get(path).status_code,403)
            # Preference endpoint independently checks the original token/browser.
            pref={"action":"save","case_id":created["case_id"],"fields":{"category":"Twin"}}
            self.assertEqual(post(other,path+"/preference",pref).status_code,403)
            # The profile has no continuity preference policy, so original browser
            # gets a semantic refusal rather than a credential denial.
            self.assertEqual(post(self.browser,path+"/preference",pref).status_code,400)
            ending={"action":"end_session","opening_key":self.body["opening_key"]}
            self.assertEqual(post(other,path+"/draft-access",ending).status_code,403)
            self.assertTrue(post(self.browser,path+"/draft-access",ending).json()["new_chat_required"])
            self.assertEqual(self.browser.get(path).status_code,403)


class TransportPolicy(SimpleTestCase):
    def test_production_exact_hosts_and_origins(self):
        self.assertEqual(http_security.production_http(["Example.invalid","localhost","[::1]"],
                                                      ["https://example.invalid","https://localhost:8443","https://[::1]"]),
                         ["example.invalid","localhost","[::1]"])
        for h in ("*",".example.invalid","https://example.invalid","site:9000","site/path","foo..bar","x\n.example",""):
            with self.subTest(host=h),self.assertRaises(ImproperlyConfigured):
                http_security.production_http([h],[])
        for origin in ("http://example.invalid","https://evil.invalid","https://*.example.invalid","https://example.invalid/",
                       "https://example.invalid:","https://@example.invalid","https://example.invalid:99999","https://example.invalid?"):
            with self.subTest(origin=origin),self.assertRaises(ImproperlyConfigured):
                http_security.production_http(["example.invalid"],[origin])

    def test_peer_trust_explicit_and_canonical(self):
        req=RequestFactory().get("/",REMOTE_ADDR="192.0.2.2",HTTP_X_REAL_IP="203.0.113.6",HTTP_X_FORWARDED_FOR="198.51.100.4")
        with override_settings(AXON_TRUST_PROXY_CLIENT_IP=False):
            self.assertEqual(http_security.peer(req),"192.0.2.2")
        with override_settings(AXON_TRUST_PROXY_CLIENT_IP=True):
            self.assertEqual(http_security.peer(req),"203.0.113.6")
            req.META["HTTP_X_REAL_IP"]="203.0.113.6,198.51.100.4"
            self.assertEqual(http_security.peer(req),"192.0.2.2")
        self.assertEqual(http_security.canonical_ip("::ffff:192.0.2.2"),"192.0.2.2")
        self.assertEqual(http_security.canonical_ip("2001:db8:1:2::123"),"2001:db8:1:2::/64")

    @override_settings(AXON_HTTP_GUARDS=True,AXON_HTTP_GUARD_LIMITS={"login_account":2})
    def test_guard_key_opaque_atomic_and_per_request(self):
        cache=caches["http_guard"];cache.clear();self.addCleanup(cache.clear)
        req=RequestFactory().post("/",REMOTE_ADDR="192.0.2.4")
        key=http_security.login_account(req,"synthetic-marker")
        self.assertNotIn("synthetic-marker",key)
        self.assertNotIn("192.0.2.4",key)
        self.assertEqual(http_security.login_account(req,"SYNTHETIC-MARKER"),key)
        self.assertEqual(cache.get(key),1)
        key2=http_security.login_account(RequestFactory().post("/",REMOTE_ADDR="192.0.2.4"),"synthetic-marker")
        self.assertEqual(key,key2);self.assertEqual(cache.get(key),2)
        with self.assertRaises(http_security.Throttled):
            http_security.login_account(RequestFactory().post("/",REMOTE_ADDR="192.0.2.4"),"synthetic-marker")
        http_security.login_success(key)
        self.assertIsNone(cache.get(key))

    @override_settings(AXON_HTTP_GUARDS=True,AXON_HTTP_GUARD_LIMITS={"login_account":2})
    def test_guard_backend_failure_is_categorical(self):
        with patch("axon.http_security.caches",{"http_guard":SimpleNamespace(add=lambda *a,**kw: (_ for _ in ()).throw(RuntimeError("synthetic-sensitive-detail")))}):
            with self.assertRaises(http_security.GuardUnavailable) as caught:
                http_security.login_account(RequestFactory().post("/",REMOTE_ADDR="192.0.2.4"),"synthetic-marker")
        self.assertNotIn("synthetic-sensitive-detail",str(caught.exception))

    def test_framework_log_strips_request_reason_and_exception(self):
        import logging
        rec=logging.LogRecord("django.security.csrf",logging.WARNING,"",0,"token %s",("synthetic-sensitive-marker",),None)
        rec.status_code=403;rec.request=object();rec.exc_text="synthetic-sensitive-marker"
        self.assertTrue(http_security.SafeHTTPLog().filter(rec))
        self.assertEqual(rec.getMessage(),"django.security.csrf HTTP 403")
        self.assertIsNone(rec.request)
        self.assertIsNone(rec.exc_text)
