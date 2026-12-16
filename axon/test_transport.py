"""Strictly offline. Replace the TLS connection constructor for every test."""
import json
from unittest import TestCase
from unittest.mock import patch

from .channels.transport import Rejected, Unknown, send


class TransportTests(TestCase):
    def setUp(self):
        mock = patch("axon.channels.transport.HTTPSConnection", autospec=True)
        self.factory = mock.start()
        self.addCleanup(mock.stop)
        self.conn = self.factory.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.args = dict(provider="instagram", account="123", token="test-secret",
                         version="v27.0", recipient="987", text="Привет, мир!")

    def deliver(self, response, **args):
        self.response.read.return_value = json.dumps(response).encode()
        return send(**(self.args | args))

    def request(self, host, path):
        self.factory.assert_called_once_with(host, timeout=10)
        self.conn.connect.assert_called_once()
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once()
        call = self.conn.request.call_args
        self.assertEqual(call.args, ("POST", path))
        self.assertEqual(call.kwargs["headers"]["Content-Type"], "application/json")
        return call.kwargs["headers"], json.loads(call.kwargs["body"])

    def test_telegram_only_bot_token_in_fixed_path(self):
        key = self.deliver({"ok": True, "result": {"message_id": 34}},
                           provider="telegram", version="", token="123:local-test")
        self.assertEqual(key, "34")
        headers, body = self.request("api.telegram.org", "/bot123:local-test/sendMessage")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(body, {"chat_id": "987", "text": "Привет, мир!"})

    def test_instagram_login_utf8_byte_limit(self):
        key = self.deliver({"recipient_id": "987", "message_id": "mid.1"}, text="Я" * 500)
        self.assertEqual(key, "mid.1")
        headers, body = self.request("graph.instagram.com", "/v27.0/123/messages")
        self.assertEqual(headers["Authorization"], "Bearer test-secret")
        self.assertEqual(body, {"recipient": {"id": "987"}, "message": {"text": "Я" * 500}})

    def test_whatsapp_uses_bsuid_recipient_without_to(self):
        key = self.deliver({"messages": [{"id": "wamid.X="}]}, provider="whatsapp", recipient="US.12ABC")
        self.assertEqual(key, "wamid.X=")
        headers, body = self.request("graph.facebook.com", "/v27.0/123/messages")
        self.assertEqual(headers["Authorization"], "Bearer test-secret")
        self.assertEqual(body, {"messaging_product": "whatsapp", "recipient_type": "individual",
                                "recipient": "US.12ABC", "type": "text", "text": {"body": "Привет, мир!"}})

    def test_whatsapp_phone_uses_to_without_bsuid(self):
        self.deliver({"messages": [{"id": "wamid.1"}]}, provider="whatsapp")
        _, body = self.request("graph.facebook.com", "/v27.0/123/messages")
        self.assertEqual(body["to"], "987")
        self.assertNotIn("recipient", body)

    def test_reject_before_connection(self):
        for invalid in [dict(account="../"), dict(provider="other"), dict(text=" "),
                        dict(version="latest"), dict(version="v27.0/other"), dict(token="bad\r\nx"),
                        dict(recipient="user"), dict(text="Я" * 501), dict(text="\ud800"),
                        dict(provider="telegram", token="456:other"),
                        dict(provider="telegram", token="123:path/evil"),
                        dict(provider="whatsapp", recipient="US.123/4"),
                        dict(provider="whatsapp", text="x" * 4097)]:
            with self.subTest(invalid=invalid), self.assertRaises(Rejected):
                self.deliver({}, **invalid)
        self.factory.assert_not_called()

    def test_timeout_before_post_rejected(self):
        self.conn.connect.side_effect = TimeoutError("test-secret")
        with self.assertRaises(Rejected) as err:
            self.deliver({})
        self.assertNotIn("test-secret", repr(err.exception))
        self.assertIsNone(err.exception.__context__)
        self.conn.request.assert_not_called()
        self.conn.close.assert_called_once()

    def test_post_timeout_unknown_no_redelivery_no_secret(self):
        self.conn.request.side_effect = TimeoutError("/bot123:test-secret/sendMessage")
        with self.assertRaises(Unknown) as err:
            self.deliver({}, provider="telegram", token="123:test-secret")
        self.assertNotIn("test-secret", repr(err.exception))
        self.assertIsNone(err.exception.__context__)
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once()

    def test_redirect_is_never_followed(self):
        self.response.status = 307
        with self.assertRaises(Unknown):
            self.deliver({})
        self.factory.assert_called_once()
        self.conn.request.assert_called_once()
        self.response.read.assert_not_called()

    def test_http_and_api_errors(self):
        for status, failure in [(401, Rejected), (429, Rejected), (408, Unknown), (503, Unknown)]:
            with self.subTest(status=status), self.assertRaises(failure):
                self.response.status = status
                self.deliver({"error": {"message": "test-secret"}})
        self.response.status = 200
        with self.assertRaises(Rejected):
            self.deliver({"ok": False}, provider="telegram", token="123:test-secret")
        with self.assertRaises(Rejected):
            self.deliver({"error": {"message": "test-secret"}})

    def test_unusable_or_contradictory_receipts_are_unknown(self):
        for data, args in [({}, {}), ({"message_id": "x", "recipient_id": "001"}, {}),
                           ({"message_id": "x", "error": {}}, {}), ({"message_id": "x" * 257}, {}),
                           ({"messages": [{"id": "a"}, {"id": "b"}]}, {"provider": "whatsapp"}),
                           ({"ok": True, "result": {"message_id": 0}},
                            {"provider": "telegram", "token": "123:test-secret"})]:
            with self.subTest(data=data), self.assertRaises(Unknown):
                self.deliver(data, **args)
        for raw in (b"", b"not-json", b"x" * 65537):
            self.response.read.return_value = raw
            with self.assertRaises(Unknown):
                send(**self.args)
        self.response.read.assert_called_with(65537)
