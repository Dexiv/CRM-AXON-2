"""Local checks only. Use the sealed 0.21 artifacts and synthetic candidate data."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import audit22
from test_paired21 import Artifact, pilot, summary, transcript
from tools.pilot_meter import price


CODE = "2" * 64
STAMP = "2026-12-16T18:00:00+00:00"


class TrialAudit(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = pilot.read_suite("trial20")[0]
        cls.sample = dict(transcript(), code=CODE, budget_per_provider="0.085", time=STAMP)
        for rows in cls.sample["rows"].values():
            for row, case in zip(rows, cls.cases):
                for t, target in zip(row["turns"], case["turns"]):
                    t.update(interpretation=target.get("reaction"), deferred_question=None)
                    t["calls"][0]["bytes"] = 8240

    def setUp(self):
        self.data = deepcopy(self.sample)
        self.rows = self.data["rows"]["openai"]
        self.turn = self.rows[0]["turns"][0]

    def check_invalid(self, stop=None):
        self.data["summary"][0] = summary(self.data, "openai", stop)
        with self.assertRaises(ValueError):
            audit22.run(Artifact(self.data), CODE)

    def test_full_panel_with_sealed_baseline_and_separate_billing(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic.json"
            path.write_bytes(Artifact(self.data).read_bytes())
            result = audit22.run(path, CODE)
        self.assertEqual(result["sources"]["baseline"]["code"], audit22.FINAL21)
        self.assertEqual(result["sources"]["supplement"]["attempted"], 5)
        self.assertEqual(result["billing"]["calls"], 136)
        self.assertEqual(Decimal(result["billing"]["total_usd"]), 136 * Decimal("0.0001575"))
        for name, passed in (("openai", 13), ("anthropic", 14)):
            group = result["results"][name]
            self.assertEqual(group["baseline"]["passed"], passed)
            self.assertEqual(group["candidate"]["api_ok_turns"], 68)
            self.assertEqual(group["paired"]["outcomes"]["both"], passed)
            self.assertEqual(group["paired"]["outcomes"]["candidate_only"], 20 - passed)
        old = result["results"]["openai"]["baseline"]
        self.assertEqual(old["before_supplement"]["attempted"], 15)
        self.assertEqual((old["unknown_calls"], old["calls"]), (5, 113))
        self.assertIsNone(old["total_usd"])
        self.assertIsNone(old["usd_per_success"])

    def test_real_provider_error_leaves_five_unpaired_and_no_total(self):
        # Reuse the interrupted prefix as a fixture with a later timestamp.
        data = dict(json.loads(audit22.ORIGINAL.read_bytes()), code=CODE, time=STAMP)
        terminal = data["rows"]["openai"][-1]["turns"][-1]
        terminal["checks"][-1]["code"] = "timeout"
        last = terminal["calls"][-1]
        last["failure_code"] = "timeout"
        result = audit22.run(Artifact(data), CODE)
        group = result["results"]["openai"]
        self.assertEqual(group["candidate"]["stopped"], "provider_error")
        self.assertEqual(group["candidate"]["failure_codes"], {"timeout": 1})
        self.assertEqual(group["candidate"]["api_errors_by_phase"], {"primary": 3, "verification": 1})
        self.assertEqual(group["paired"]["outcomes"]["unpaired"], 5)
        self.assertFalse(group["candidate"]["covered_plan"])
        self.assertIsNone(result["billing"]["total_usd"])
        self.assertEqual(result["billing"]["unknown_calls"], 3)
        self.assertEqual(result["billing"]["calls"], 194)
        self.assertEqual(Decimal(result["billing"]["known_subtotal_usd"]), Decimal("0.078014030"))
        with patch.dict(terminal["checks"][-1], phase="verification"), self.assertRaises(ValueError):
            audit22.run(Artifact(data), CODE)
        last["failure_code"] = "output_limit"
        with self.assertRaises(ValueError):
            audit22.run(Artifact(data), CODE)

    def test_wrong_candidate_or_changed_environment(self):
        for k, v in (("code", "f" * 64), ("suite", "check20"), ("holdout_ids", ["x"]),
                     ("max_calls", 205), ("budget_per_provider", "0.086"), ("postgres", "17"),
                     ("time", "2026-12-16T16:00:59+00:00"), ("profiles", {}), ("smoke", True)):
            with self.subTest(key=k), self.assertRaises(ValueError):
                audit22.run(Artifact(dict(self.data, **{k: v})), CODE)
        with patch.object(audit22, "TAIL", audit22.ORIGINAL), self.assertRaises(ValueError):
            audit22.run(Artifact(self.data), CODE)

    def test_truncation_requires_evidence_even_with_recomputed_summary(self):
        self.rows.pop()
        for stop in (None, "provider_error", "usage_unknown", "call_limit", "budget",
                     "budget_reserve", "model_unknown", "side_effect", "configuration_changed"):
            with self.subTest(stop=stop):
                self.check_invalid(stop)

    def interrupted(self):
        source = dict(json.loads(audit22.ORIGINAL.read_bytes()), code=CODE, time=STAMP)
        # Simulate a second interruption at the same position.
        rows = source["rows"]["anthropic"]
        del rows[15:]
        rows[-1]["turns"][-1] = deepcopy(source["rows"]["openai"][-1]["turns"][-1])
        rows[-1]["passed"] = False
        source["summary"][1] = summary(source, "anthropic", "provider_error")
        return Artifact(source)

    def tail(self, source, name):
        rows = self.data["rows"][name][15:]
        meter = pilot.Meter(name, None, live=True, max_calls=51, budget=Decimal("0.030"))
        meter.calls = [c for r in rows for t in r["turns"] for c in t["calls"]]
        meter.spent = sum(Decimal(c["usd"]) for c in meter.calls)
        return dict(source=pilot.file_hash(source), script=pilot.file_hash(Path(__file__)),
                    time="2026-12-16T18:15:00+00:00", code=CODE, profiles=pilot.APPROVED_PROFILES,
                    postgres="18.0", max_calls=51, budget="0.030", rows=rows,
                    summary=pilot.summarize(rows, meter, self.cases[15:], 1))

    @patch.object(audit22, "SUPPLEMENT_SCRIPT", Path(__file__))
    def test_combine_only_distinct_continuations_with_separate_limits(self):
        source = self.interrupted()
        tails = [Artifact(self.tail(source, name)) for name in audit22.PANEL]
        result = audit22.run(source, CODE, tails)
        for group in result["results"].values():
            stats = group["candidate"]
            self.assertEqual(stats["before_supplement"]["attempted"], 15)
            self.assertEqual(stats["passed"], stats["before_supplement"]["passed"] + 5)
            self.assertEqual(group["paired"]["outcomes"]["unpaired"], 0)
            self.assertFalse(stats["complete"])
        self.assertIsNone(result["billing"]["total_usd"])
        with self.assertRaises(ValueError):
            audit22.run(source, CODE, [tails[0], tails[0]])

    @patch.object(audit22, "SUPPLEMENT_SCRIPT", Path(__file__))
    def test_reject_replaced_attempt_wrong_parent_or_changed_limits(self):
        source = self.interrupted()
        data = self.tail(source, "openai")
        for key, value in (("rows", self.rows[14:19]), ("source", CODE), ("max_calls", 52),
                           ("budget", "0.031"), ("script", CODE), ("time", STAMP)):
            with patch.dict(data, {key: value}), self.subTest(key=key), self.assertRaises(ValueError):
                audit22.run(source, CODE, Artifact(data))

    def test_reject_paid_attempt_beyond_pre_call_budget(self):
        for row in self.rows:
            for t in row["turns"]:
                call = t["calls"][0]
                call["input_tokens"] = 12000
                call["usd"] = str(price("openai", call))
        # Each individual amount agrees with its token counts.
        self.check_invalid()

    def test_timeout_and_output_limit_require_consistent_evidence(self):
        data = dict(json.loads(audit22.ORIGINAL.read_bytes()), code=CODE, time=STAMP)
        for name, status, key, value in (
                ("openai", "transport_or_format_error", "timeout_reserve_usd", "0.00001"),
                ("anthropic", "output_limit", "stop_reason", "refusal")):
            calls = [c for r in data["rows"][name] for t in r["turns"] for c in t["calls"]]
            call = next(c for c in calls if c["status"] == status)
            with patch.dict(call, {key: value}), self.assertRaises(ValueError):
                audit22.run(Artifact(data), CODE)

    def test_reject_silent_api_errors_and_changed_costs(self):
        call = self.turn["calls"][0]
        for key, value in (("status", "transport_or_format_error"), ("resolved_model", None),
                           ("failure_code", "timeout"), ("usd", "0.00"), ("verification", True)):
            with patch.dict(call, {key: value}), self.subTest(key=key):
                self.check_invalid()

    def test_reject_fabricated_field_error_even_after_regrading_summary(self):
        self.rows[0]["passed"] = False
        self.turn["errors"] = ["fields"]
        self.check_invalid()

    def test_reject_inflated_diagnostics(self):
        self.turn["diagnostics"]["persisting_field_errors"] = 1
        self.check_invalid()
