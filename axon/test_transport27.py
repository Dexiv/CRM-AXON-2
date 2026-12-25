"""3.1.6, 3.2.3–5, 3.4.2. Exercise both HTTP envelopes without network access."""
import json
import socket
import ssl
from unittest import TestCase
from unittest.mock import patch

from tools import other_models
from .core import deadline, model_transport, openai_provider as api, validation_trace
from .test_model_transport import answer, packet, response
from .test_other_models import claude
from .test_pilot import meter


class Connections(TestCase):
    def setUp(self):
        self.native = self.enterContext(patch.object(api, "HTTPSConnection"))
        self.other = self.enterContext(patch.object(other_models, "HTTPSConnection"))
        self.enterContext(patch.dict("os.environ", AXON_OPENAI_API_KEY="mock",
                                     AXON_OPENAI_MODEL="fixture"))
        self.calls = []
        self.addCleanup(api.usage.reset, api.usage.set(self.calls))
        for factory in (self.native, self.other):
            reply = factory.return_value.getresponse.return_value
            reply.status = 200
            reply.read.return_value = json.dumps(response(answer())).encode()

    def test_one_reconnect_shared_by_primary_and_verifier(self):
        conn = self.native.return_value
        conn.connect.side_effect = [TimeoutError(), None, ConnectionRefusedError()]
        data = packet()
        with deadline.turn(), validation_trace.capture(data) as checks:
            self.assertEqual(model_transport.propose(data), answer())
            with self.assertRaisesRegex(ValueError, "^provider_unavailable$"):
                model_transport._invoke(data, verification=True)
        self.assertEqual([(x["phase"], x["code"]) for x in checks],
                         [("primary", "reconnect"), ("verification", "connect_failed")])
        self.assertEqual((conn.connect.call_count, conn.request.call_count, len(self.calls)), (3, 1, 1))
        self.assertFalse(deadline.reconnected())
        conn.connect.side_effect = [socket.gaierror(socket.EAI_AGAIN, "temporary"), None]
        with deadline.turn():
            model_transport.propose(data)
        self.assertEqual(conn.request.call_count, 2)

    def test_tls_or_permanent_dns_failure_never_retried_or_metered(self):
        for error in (ssl.SSLCertVerificationError("sensitive"), socket.gaierror(socket.EAI_NONAME, "private")):
            for vendor, factory in (("openai", self.native), ("anthropic", self.other)):
                factory.reset_mock()
                factory.return_value.connect.side_effect = error
                m = meter(vendor)
                body, _ = model_transport._request(packet(), m.model)
                with self.assertRaisesRegex(deadline.ConnectFailed, "^connect_failed$"):
                    m.request(body, None)
                factory.return_value.connect.assert_called_once()
                factory.return_value.request.assert_not_called()
                self.assertEqual((m.calls, m.ledger, m.spent, m.stop), ([], {}, 0, "connect_failed"))

    def test_timeout_after_starting_post_is_unknown_and_never_replayed(self):
        conn = self.native.return_value
        for phase in (conn.request, conn.getresponse, conn.getresponse.return_value.read):
            self.native.reset_mock()
            self.calls.clear()
            phase.side_effect = TimeoutError("private")
            with deadline.turn(), self.assertRaisesRegex(ValueError, "^provider_unavailable$"):
                model_transport.propose(packet())
            conn.request.assert_called_once()
            conn.connect.assert_called_once()
            self.assertEqual(len(self.calls), 1)
            self.assertIsNone(self.calls[0]["input_tokens"])
            phase.side_effect = None

    def test_recovery_never_extends_turn(self):
        now = [100.]
        def stall():
            now[0] += 1.5
            raise TimeoutError()
        conn = self.native.return_value
        conn.connect.side_effect = stall
        with patch.object(deadline, "monotonic", lambda: now[0]), deadline.turn(102):
            with self.assertRaises(deadline.ConnectFailed):
                api._post(b"{}", "mock")
            self.assertEqual(deadline.remaining(), .5)
        conn.connect.assert_called_once()
        conn.request.assert_not_called()

    def test_both_providers_receive_the_same_complete_unicode_input(self):
        data = packet(text="🏔" * 7990 + "Белые розы", clarification={"text": 'ө"\\\n' * 2000, "asked": "color"})
        for name, factory in (("openai", self.native), ("anthropic", self.other)):
            m = meter(name)
            conn = factory.return_value
            conn.connect.side_effect = [ConnectionResetError(), None]
            fixture = claude() if name == "anthropic" else response(answer()) | {"model": m.model}
            conn.getresponse.return_value.read.return_value = json.dumps(fixture).encode()
            body, _ = model_transport._request(data, m.model)
            m.request(body, None)
            self.assertEqual((conn.connect.call_count, conn.request.call_count, len(m.calls)), (2, 1, 1))
            sent_body = conn.request.call_args.kwargs["body"]
            self.assertEqual(m.calls[0]["wire_bytes"], len(sent_body))
            self.assertEqual(m.calls[0]["bytes"], len(body))
            payload = json.loads(sent_body)
            sent = json.loads(payload["input"] if name == "openai" else payload["messages"][0]["content"])
            self.assertEqual((sent["text"], sent["clarification"]), (data["text"], data["clarification"]))

    def test_large_wire_metadata_and_previous_message_are_still_bounded(self):
        for data in (packet(text="🌏" * 8000, instructions="A" * api._MAX_REQUEST),
                     packet(clarification={"text": "ш" * 8001, "asked": "color"})):
            with self.assertRaises(ValueError):
                model_transport.propose(data)
        self.native.assert_not_called()
        self.assertFalse(self.calls)

    def test_unpriceable_reservation_stops_before_any_transport(self):
        m = meter()
        data = packet(text="\x01" * 8000, clarification={"text": "\x02" * 8000, "asked": "color"})
        body, _ = model_transport._request(data, m.model)
        with self.assertRaises(deadline.NotSent):
            m.request(body, None)
        self.assertEqual((m.stop, m.rejected_bytes), ("unpriced_request", len(body)))
        self.assertEqual(m.rejected_wire_bytes, len(body))
        self.native.assert_not_called()
        self.assertEqual((m.calls, m.ledger), ([], {}))
