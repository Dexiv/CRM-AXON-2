"""Pilot controls with synthetic fixtures only."""
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

from tools import model_pilot as pilot, pilot_meter as cost
from .core import model_transport
from .test_model_transport import answer, packet
from .test_other_models import claude, google, qwen


def meter(provider="openai", budget="0.25", limit=5):
    return cost.Meter(provider, "local-test-key", live=True, max_calls=limit, budget=Decimal(budget))


def send(instance):
    body, _ = model_transport._request(packet(), instance.model)
    return instance.request(body, "pilot-only")


class PilotTests(TestCase):
    def test_fixed_data_and_portable_profiles(self):
        self.assertEqual(pilot.file_hash(pilot.BANK), pilot.BANK_SHA256)
        data = json.loads(pilot.BANK.read_text("utf-8"))
        self.assertEqual({case["profile"] for case in data["cases"]}, set(pilot.APPROVED_PROFILES))
        self.assertEqual(sum(len(case["turns"]) for case in data["cases"]), 42)

    @patch.dict("os.environ", AXON_PILOT_QWEN_WORKSPACE="ws-test")
    def test_paid_path_with_fake_http_for_every_provider(self):
        fixture = cost.envelope(answer(), {"input_tokens": 100, "output_tokens": 20,
                                           "input_tokens_details": {"cached_tokens": 10, "cache_write_tokens": 20}})
        fixture["model"] = cost.RATES["openai"][0]
        gemini = "0.0001464" if cost.RATES["gemini"] == cost.gemini_rate(2026) else "0.0002928"
        for name, result, usd in (("openai", fixture, "0.0000196"),
                                  ("openai_terra", {**fixture, "model": "gpt-6.1-terra"}, "0.0001955"),
                                  ("gemini", google(), gemini),
                                  ("qwen", qwen(), "0.00002306"),
                                  ("anthropic", claude(), "0.000013125")):
            with self.subTest(name=name), patch("tools.other_models.HTTPSConnection") as external, \
                    patch("axon.core.openai_provider.HTTPSConnection") as native:
                client = native if cost.VENDORS[name] == "openai" else external
                reply = client.return_value.getresponse.return_value
                reply.status = 200
                reply.read.return_value = json.dumps(result).encode()
                m = meter(name)
                self.assertEqual(cost.api._answer(send(m), ("intent", "changes", "ask")), answer())
                self.assertEqual(m.spent, Decimal(usd))
                self.assertEqual(m.calls[0]["resolved_model"], m.model)
                self.assertNotIn(m.key, str(m.calls))
                self.assertNotIn("Белые", str(m.calls))
                self.assertIsNone(m.stop)
                self.assertEqual(native.call_count + external.call_count, 1)

    def test_four_models_share_three_credential_slots(self):
        with patch.dict("os.environ", {"AXON_PILOT_OPENAI": "fake-a", "AXON_PILOT_GEMINI": "fake-b",
                                      "AXON_PILOT_ANTHROPIC": "fake-c"}, clear=True):
            keys = pilot.credentials(pilot.PANELS["all"], True)
            self.assertEqual(len(keys), 4)
            self.assertEqual(keys["openai"], keys["openai_terra"])
            self.assertEqual(len(set(keys.values())), 3)
            self.assertEqual(set(pilot.credentials(cost.RATES, False).values()), {None})
        self.assertEqual(cost.gemini_rate(2026)[1:3], ("0.75", "3.75"))
        self.assertEqual(cost.gemini_rate(2027)[1:3], ("1.50", "7.50"))

    def test_core_and_opt_in_qwen_without_google(self):
        with patch.dict("os.environ", {"AXON_PILOT_OPENAI": "fake-a",
                                       "AXON_PILOT_ANTHROPIC": "fake-b"}, clear=True):
            self.assertEqual(set(pilot.credentials(pilot.PANELS["core"], True)), {"openai", "anthropic"})
            with patch.dict("os.environ", AXON_PILOT_QWEN="fake-c"):
                with self.assertRaises(ValueError):
                    pilot.credentials(pilot.PANELS["qwen-suite"], True)
                with patch.dict("os.environ", AXON_PILOT_QWEN_WORKSPACE="ws-test"):
                    keys = pilot.credentials(pilot.PANELS["qwen-suite"], True)
                    self.assertEqual(set(keys), {"openai", "anthropic", "qwen"})
                    keys = pilot.credentials(pilot.PANELS["qwen-control"], True)
                    self.assertEqual(keys["openai"], keys["openai_terra"])
                    self.assertNotIn("gemini", keys)

    def test_terra_cannot_bypass_shared_budget_or_unknown_charge(self):
        with patch.object(cost, "remote") as request:
            for spent in (Decimal("0.049"), None):
                m = cost.Meter("openai_terra", "fake", live=True, max_calls=9,
                               budget=Decimal("0.05"), ledger={"openai": spent})
                with self.assertRaises(ValueError):
                    send(m)
                self.assertEqual(m.stop, "budget_reserve")
            request.assert_not_called()

    def test_wrong_or_unknown_model_rejects_answer_and_blocks_shared_ledger(self):
        fixture = cost.envelope(answer(), {"input_tokens": 100, "output_tokens": 20,
                                           "input_tokens_details": {"cached_tokens": 0}})
        for resolved in (None, "", "gpt-6.1-terra", "gpt-6-luna-2026-12-13",
                         "gpt-6-luna-preview", "local-test-key", ["gpt-6-luna"]):
            with self.subTest(resolved=resolved), patch("axon.core.openai_provider.HTTPSConnection") as http:
                reply = http.return_value.getresponse.return_value
                reply.status = 200
                reply.read.return_value = json.dumps({**fixture, "model": resolved}).encode()
                m = meter()
                with self.assertRaisesRegex(ValueError, "pilot_model_identity"):
                    send(m)
                self.assertEqual(m.stop, "model_mismatch" if resolved else "model_unknown")
                self.assertIsNone(m.ledger["openai"])
                self.assertEqual(m.calls[0]["input_tokens"], 100)
                self.assertIsNone(m.calls[0]["usd"])
                self.assertIsNone(m.calls[0]["resolved_model"])
                self.assertNotIn(m.key, str(m.calls))
                summary = pilot.summarize([], m, [{"turns": [], "profile": "x"}], 1)
                self.assertFalse(summary["complete"])
                self.assertIsNone(summary["total_usd"])
                terra = cost.Meter("openai_terra", m.key, live=True, max_calls=5,
                                   budget=m.budget, ledger=m.ledger)
                with self.assertRaises(ValueError):
                    send(terra)
                http.assert_called_once()

    @patch.dict("os.environ", AXON_PILOT_QWEN_WORKSPACE="ws-test")
    def test_mismatched_external_versions_never_use_requested_price(self):
        for candidate, fixture in (("gemini", google() | {"modelVersion": "gemini-3.8-flash-lite"}),
                                   ("anthropic", claude() | {"model": "claude-haiku-5-5-preview"}),
                                   ("qwen", qwen() | {"model": "qwen3.8-flash-preview"})):
            with self.subTest(candidate=candidate), patch("tools.other_models.HTTPSConnection") as http:
                reply = http.return_value.getresponse.return_value
                reply.status = 200
                reply.read.return_value = json.dumps(fixture).encode()
                m = meter(candidate)
                with self.assertRaises(ValueError):
                    send(m)
                self.assertIsNotNone(m.stop)
                self.assertIsNone(m.ledger[m.vendor])
                self.assertIsNone(m.calls[0]["usd"])
                self.assertIsNone(m.calls[0]["resolved_model"])

    def test_unknown_usage_stops_billing_and_is_not_zero(self):
        with patch.object(cost, "remote", return_value=({}, {"resolved_model": "gpt-6-luna"})) as request:
            m = meter()
            send(m)
            with self.assertRaises(ValueError):
                send(m)
            request.assert_called_once()
            self.assertEqual(m.stop, "usage_unknown")
            self.assertIsNone(pilot.summarize([], m, [{"turns": [], "profile": "x"}], 1)["total_usd"])

    def test_call_limit_and_budget_before_request(self):
        with patch.object(cost, "remote") as request:
            for m in (meter(budget="0.0001"), meter(limit=0)):
                with self.assertRaises(ValueError):
                    send(m)
            request.assert_not_called()

    def test_offline_never_uses_remote(self):
        m = meter()
        m.live = False
        m.script = answer()
        with patch.object(cost, "remote") as request:
            send(m)
            request.assert_not_called()

    def test_invalid_cost_metrics_and_unknown_cache(self):
        for read in (None, -1, True, 101):
            counts = dict(input_tokens=100, output_tokens=1, cache_read_tokens=read, cache_write_tokens=0)
            self.assertIsNone(cost.price("openai", counts))

    def test_context_types_extra_question_and_incorrect_handoff(self):
        expected = dict(facts={"flag": False}, mode="waiting", ask=[], script={"intent": "handoff"})
        actual = dict(fields={"flag": 0}, mode="waiting", asked="flag", reason="provider_error",
                      quote_kgs="200.00")
        issues = pilot.grades(expected, actual, {"flag": False}, {"flag": False})
        self.assertEqual(set(issues), {"fields", "context_loss", "extra_question", "handoff_reason",
                                       "wrong_quote", "quote_on_wrong_facts", "model_error"})

    def test_all_turns_and_failures_count_toward_success_cost(self):
        m = meter()
        m.calls = [{"usd": "0.01", "ms": 12, "verification": False},
                   {"usd": "0.02", "ms": 15, "verification": True}]
        m.spent = Decimal("0.03")
        rows = [{"id": str(n), "profile": "x", "finished": True, "passed": ok, "turns": [
            {"ms": n, "mode": "auto", "errors": [] if ok else ["fields"]}]} for ok, n in [(True, 30), (False, 90)]]
        report = pilot.summarize(rows, m, rows, 1)
        self.assertEqual(Decimal(report["usd_per_success"]), Decimal("0.03"))
        self.assertEqual(report["p95_turn_ms"], 90)
        self.assertEqual(report["second_reads"], 1)

