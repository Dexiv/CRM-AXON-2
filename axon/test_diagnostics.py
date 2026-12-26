"""Reporting retains metered calls across a failed business commit."""
import os
from unittest.mock import patch

from django.test import TestCase

from .core import openai_provider
from .intake import IntakeTurn
from .models import Audit, Organization
from .test_api import BASE, command
from .test_intake import General
from .test_provider import response

URL = BASE + "/diagnostics"


class Diagnostics(General, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {
            "AXON_OPENAI_API_KEY": "mock-key", "AXON_OPENAI_MODEL": "mock-model",
            "AXON_MODEL_ORGS": str(self.org.pk)}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))
        self.transport.return_value = response({"intent": "clarify", "changes": []}) | {
            "usage": {"input_tokens": 45, "output_tokens": 7}}

    def test_boundaries_and_scope(self):
        worker, _ = self.employee("other")
        self.assertEqual(self.guest.get(URL).status_code, 403)
        self.assertEqual(worker.get(URL).status_code, 403)
        self.assertEqual(self.admin.get(URL+"?limit=2001").status_code, 400)
        org = Organization.objects.create(name="Elsewhere", slug="elsewhere")
        Audit.objects.create(tenant=org, topic="case.command", payload={"handoff_reason": "foreign"})
        self.assertEqual(self.admin.get(URL).json()["sample"]["events"], 0)
        self.text("Тема: Скрыто")
        trial = self.text("Как узнать про доставку?")
        self.assertEqual(trial["mode"], "auto")
        self.text("Оператор")
        report = self.admin.get(URL).json()
        self.assertNotIn("foreign", str(report))
        self.assertNotIn("Скрыто", str(report))
        self.assertNotIn("доставку", str(report))
        self.assertEqual(report["handoffs"], {"human_requested": 1})
        self.assertEqual(report["commands"], 3)
        usage = report["remote"]
        self.assertEqual(usage["models"], {"configured": 1})
        self.assertEqual((usage["calls"], usage["input_tokens"], usage["output_tokens"]), (1, 45, 7))
        self.assertIsNone(usage["cost"])
        self.assertEqual(usage["p50_turn_ms"], usage["p95_turn_ms"])
        self.assertTrue(self.admin.get(URL+"?limit=2").json()["sample"]["truncated"])

    def test_recovery_after_provider_expense(self):
        with patch.object(IntakeTurn, "on_proposal", side_effect=ValueError("test")):
            self.text("Расскажите о доставке")
        report = self.admin.get(URL).json()
        self.assertEqual(report["remote"]["calls"], 1)
        self.assertEqual(report["handoffs"], {"turn_failed": 1})
        self.assertEqual(report["interpretations"], {})

    def test_remote_failure_and_duplicate_are_counted_once(self):
        self.transport.side_effect = TimeoutError()
        event = command("message", text="Как получить заказ?")
        self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        data = self.admin.get(URL).json()["remote"]
        self.assertEqual(data["calls"], 1)
        self.assertIsNone(data["input_tokens"])
        self.assertIsNone(data["output_tokens"])
        self.assertEqual(data["outcomes"], {"provider_error": 1})


class MalformedDiagnostics(TestCase):
    def test_arbitrary_payloads_never_become_metric_keys(self):
        from .diagnostics import summarize
        from django.utils import timezone
        stamp=timezone.now()
        private="SYNTHETIC-SECRET-AND-CONTACT"
        rows=[
          {"topic":"model.usage","created_at":stamp,"payload":{"outcome":private,
              "elapsed_ms":10**400,"calls":[{"model":private,"input_tokens":private},private]}},
          {"topic":"model.usage","created_at":stamp,"payload":{"outcome":"provider_error","elapsed_ms":11,
              "calls":[{"model":"configured","input_tokens":3,"output_tokens":5}]}},
          {"topic":"case.command","created_at":stamp,"payload":{"handoff_reason":private,
              "interpretation":{"intent":private,"usage":{"checks":[private,{"code":private}]}}}},
          {"topic":"case.command","created_at":stamp,"payload":[private]},
        ]
        result=summarize(rows,4,configured_model="configured")
        self.assertNotIn(private,str(result))
        self.assertGreaterEqual(result["sample"]["invalid"],2)
        self.assertEqual(result["remote"]["p50_turn_ms"],11)
        self.assertEqual(result["remote"]["models"],{"other":1,"configured":1})
        self.assertTrue(result["remote"]["partial"])
        self.assertIsNone(result["remote"]["input_tokens"])
        self.assertEqual(result["handoffs"],{"other":1})
