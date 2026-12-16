"""Offline negative controls for the first paid transcript's aggregate metrics."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from audit_blind19 import audit, compare


class AuditControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = json.loads((Path(__file__).resolve().parents[1]
                                 / "outputs/pilot/live-5f86e15f361e.json").read_bytes())

    def test_recompute_and_withhold_success_cost_after_early_exit(self):
        results = audit(self.source)
        for vendor, total in (("openai", "0.014620690"), ("anthropic", "0.0308133")):
            summary = results[vendor]["summary"]
            self.assertFalse(summary["complete"])
            self.assertIsNone(summary["usd_per_success"])
            self.assertEqual(summary["total_usd"], total)
            self.assertEqual(summary["passed"], 6)

    def test_tampered_usage_or_identity_is_rejected(self):
        for key, value in (("usd", "0"), ("resolved_model", "fallback"), ("output_tokens", 0)):
            data = deepcopy(self.source)
            data["rows"]["openai"][0]["turns"][0]["calls"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit(data)

    def test_transport_failure_is_neither_free_nor_a_full_run(self):
        partial = json.loads((Path(__file__).resolve().parents[1]
                              / "outputs/pilot/live-2e508fb14058.json").read_bytes())
        result = audit(partial)["openai"]
        self.assertEqual(result["unknown_calls"], 1)
        self.assertIsNone(result["summary"]["total_usd"])
        self.assertIsNone(result["projected_180_usd"])
        self.assertEqual(result["summary"]["known_subtotal_usd"], "0.003054455")
        partial["summary"][0]["total_usd"] = "0.003054455"
        with self.assertRaises(ValueError):
            audit(partial)

    def test_duplicate_and_false_success_cannot_count_as_gains(self):
        for defect in ("same", "duplicate", "short", "pass"):
            data = deepcopy(self.source)
            if defect != "same":
                data["time"] = "distinct"
            rows = data["rows"]["openai"]
            if defect == "duplicate":
                rows[0] = rows[1]
            if defect == "short":
                rows.pop()
            if defect == "pass":
                rows[0]["passed"] = True
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                compare(self.source, data)

