"""Pure tests of the independent Gemini smoke boundary; no network access."""
from types import SimpleNamespace
from unittest import TestCase
from verify_live_webchat import WireBoundary, HOST

PATH="/v1beta/models/gemini-test:generateContent"

class WireGuardTest(TestCase):
    def test_no_key_or_body_retained_and_budget_is_actual_attempts(self):
        a=WireBoundary(2);conn=SimpleNamespace(host=HOST,port=443)
        a.begin(conn,"POST",PATH);a.end(conn,200)
        a.begin(conn,"POST",PATH);a.end(conn,"transport_error")
        with self.assertRaises(RuntimeError):a.begin(conn,"POST",PATH)
        self.assertEqual(len(a.records),2)
        self.assertEqual(a.remaining,0)
        self.assertEqual(set(a.records[0]),{"attempt","model","status","seconds"})
        self.assertEqual(a.denied,1)

    def test_quota_auth_billing_bad_endpoint_and_redirect_stop(self):
        for status in (400,401,402,403,404,429,301,307):
            b=WireBoundary(7);conn=SimpleNamespace(host=HOST,port=443)
            b.begin(conn,"POST",PATH);b.end(conn,status)
            self.assertEqual(b.stop,status)
            self.assertEqual(b.remaining,0)
            with self.assertRaises(RuntimeError):b.begin(conn,"POST",PATH)
            self.assertEqual(len(b.records),1)

    def test_refuse_external_hosts_models_url_secrets_paths_methods_ports(self):
        for host,port,method,url in (
                ("api.openai.com",443,"POST",PATH),("api.telegram.org",443,"POST",PATH),
                (HOST,444,"POST",PATH),(HOST,443,"GET",PATH),
                (HOST,443,"POST",PATH+"?key=secret"),(HOST,443,"POST","/v1beta/models/claude:generateContent"),
                (HOST,443,"POST","/v1beta/models")):
            b=WireBoundary(7)
            with self.assertRaises(RuntimeError):b.begin(SimpleNamespace(host=host,port=port),method,url)
            self.assertEqual(b.records,[])
            self.assertEqual(b.denied,1)

    def test_mock_cap_zero_disallows_every_outbound_request(self):
        b=WireBoundary(0)
        with self.assertRaises(RuntimeError):b.begin(SimpleNamespace(host=HOST,port=443),"POST",PATH)
        self.assertEqual(b.records,[])

