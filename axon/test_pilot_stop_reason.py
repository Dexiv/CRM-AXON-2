"""Synthetic HTTP responses only. A truncated paid call ends one dialogue."""
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

from tools import pilot_meter
from .test_model_transport import answer
from .test_other_models import claude
from .test_pilot import meter, send


def openai(reason="max_output_tokens", candidate="openai"):
    reply = pilot_meter.envelope(answer(), {"input_tokens": 100, "output_tokens": 1024,
                                            "input_tokens_details": {"cached_tokens": 0}})
    reply["model"] = pilot_meter.RATES[candidate][0]
    if reason is not None:
        reply.update(status="incomplete", incomplete_details={"reason": reason})
    return reply


class PilotStopReasonTests(TestCase):
    def setUp(self):
        self.http = {
            "anthropic": self.enterContext(patch("tools.other_models.HTTPSConnection")),
            "openai": self.enterContext(patch("axon.core.openai_provider.HTTPSConnection")),
        }

    def respond(self, m, fixture, status=200):
        client = self.http[m.vendor].return_value
        reply = client.getresponse.return_value
        reply.status = status
        reply.read.return_value = json.dumps(fixture).encode()
        return client.request

    def test_limit_counts_once_and_allows_only_a_new_dialogue(self):
        truncated = claude("max_tokens")
        truncated["usage"]["output_tokens"] = 1024
        for name, fixture, code, amount in (
                ("anthropic", truncated, "max_tokens", "0.000518625"),
                ("openai", openai(), "max_output_tokens", "0.000522"),
                ("openai_terra", openai(candidate="openai_terra"), "max_output_tokens", "0.00522")):
            with self.subTest(name=name):
                m = meter(name)
                request = self.respond(m, fixture)
                before = request.call_count
                with self.assertRaisesRegex(ValueError, "pilot_provider_error"):
                    send(m)
                with self.assertRaisesRegex(ValueError, "pilot_dialogue_stopped"):
                    send(m)
                self.assertEqual(request.call_count, before + 1)
                self.assertTrue(m.output_limited)
                self.assertIsNone(m.stop)
                row, = m.calls
                self.assertEqual((row["status"], row["stop_reason"]), ("output_limit", code))
                if m.vendor == "openai":
                    self.assertEqual(row["provider_status"], "incomplete")
                self.assertEqual(m.spent, Decimal(amount))
                self.assertEqual(m.ledger[m.vendor], m.spent)
                m.begin_dialogue()
                self.assertFalse(m.output_limited)
                self.respond(m, claude() if name == "anthropic" else openai(None, name))
                send(m)
                self.assertEqual(request.call_count, before + 2)
                self.assertEqual(m.calls[-1]["status"], "ok")
                self.assertGreater(m.spent, Decimal(amount))
                self.assertIsNone(m.stop)

    def test_only_explicit_limit_with_known_charge_can_continue(self):
        for name, fixture, stop in (
                ("anthropic", claude("max_tokens") | {"usage": {}}, "usage_unknown"),
                ("openai", openai() | {"usage": {"input_tokens": True}}, "usage_unknown"),
                ("anthropic", claude("max_tokens") | {"model": "claude-other"}, "model_mismatch"),
                ("openai", openai() | {"model": None}, "model_unknown")):
            with self.subTest(name=name, stop=stop):
                m = meter(name)
                request = self.respond(m, fixture)
                before = request.call_count
                with self.assertRaises(ValueError):
                    send(m)
                m.begin_dialogue()
                with self.assertRaises(ValueError):
                    send(m)
                self.assertEqual(request.call_count, before + 1)
                self.assertEqual(m.stop, stop)
                self.assertIsNone(m.ledger[m.vendor])
                self.assertIsNone(m.calls[0]["usd"])

    def test_limit_respects_call_cap_and_remaining_budget(self):
        for m, stop in ((meter(limit=1), "call_limit"), (meter(budget="0.005"), "budget_reserve"),
                        (meter(budget="0.0048"), "budget")):
            with self.subTest(stop=stop):
                fixture = openai()
                fixture["usage"]["input_tokens"] = 43000
                request = self.respond(m, fixture)
                before = request.call_count
                with self.assertRaisesRegex(ValueError, "pilot_provider_error"):
                    send(m)
                self.assertEqual(m.stop, "budget" if stop == "budget" else None)
                m.begin_dialogue()
                with self.assertRaises(ValueError):
                    send(m)
                self.assertEqual(m.stop, stop)
                self.assertEqual(request.call_count, before + 1)

    def test_refusals_unknown_codes_and_bad_responses_stop_without_leaking_text(self):
        untrusted = "local-test-key customer text"
        refusal = openai(None)
        refusal["output"][0]["content"] = [{"type": "refusal", "refusal": untrusted}]
        for name, fixture, reason in (
                ("anthropic", claude("refusal"), "refusal"),
                ("openai", refusal, "refusal"),
                ("openai", openai("content_filter"), "content_filter"),
                ("anthropic", claude(untrusted), None),
                ("openai", openai([untrusted]), None),
                ("openai", openai("max_tokens"), None),
                ("openai", openai() | {"incomplete_details": None}, None),
                ("openai", openai() | {"status": untrusted}, None),
                ("openai", openai() | {"error": {"message": untrusted}}, None),
                ("openai", openai(None) | {"output": []}, None),
                ("anthropic", claude("max_tokens") | {"role": "user"}, None),
                ("anthropic", claude("max_tokens") | {"error": {}}, None),
                ("anthropic", claude("max_tokens") | {"error": untrusted}, None)):
            with self.subTest(name=name, reason=reason):
                m = meter(name)
                request = self.respond(m, fixture)
                before = request.call_count
                with self.assertRaisesRegex(ValueError, "^pilot_provider_error$"):
                    send(m)
                self.assertFalse(m.output_limited)
                self.assertEqual(m.stop, "provider_error")
                self.assertGreater(m.spent, 0)
                row, = m.calls
                self.assertEqual(row.get("stop_reason"), reason)
                self.assertEqual(row["status"], "transport_or_format_error")
                for value in (m.key, "customer text", "Белые"):
                    self.assertNotIn(value, str(row))
                m.begin_dialogue()
                with self.assertRaises(ValueError):
                    send(m)
                self.assertEqual(request.call_count, before + 1)

    def test_http_failure_cannot_claim_a_truncation(self):
        m = meter("anthropic")
        request = self.respond(m, claude("max_tokens"), status=503)
        with self.assertRaises(ValueError):
            send(m)
        self.assertEqual(m.stop, "provider_error")
        self.assertNotIn("stop_reason", m.calls[0])
        request.assert_called_once()
