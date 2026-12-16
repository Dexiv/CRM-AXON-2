"""Corrupt one observable at a time. The redacted first run stays unchanged."""
from copy import deepcopy
import json
from unittest import TestCase

import report23 as report


class PilotAudit23(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.observation = json.loads((report.OUT / "trial23-new.json").read_bytes())
        cls.meta = dict(profiles=report.pilot.APPROVED_PROFILES, postgres=cls.observation["postgres"])

    def setUp(self):
        self.data = deepcopy(self.observation)
        self.row = self.data["rows"]["openai"][0]
        self.target = self.row["turns"][1]

    def check(self):
        return report.inspect(self.data, "new", self.meta)

    def test_first_run_and_release_are_not_interchangeable(self):
        self.check()
        with self.assertRaises(ValueError):
            report.inspect(self.data, "final", self.meta)

    def test_wrong_bank_and_wrong_price(self):
        self.data["cases"] = "changed"
        with self.assertRaises(ValueError):
            self.check()
        self.data["cases"] = self.observation["cases"]
        self.target["calls"][-1]["usd"] = "0"
        with self.assertRaises(ValueError):
            self.check()

    def test_unverified_deletion_and_changed_grade(self):
        self.target["checks"] = []
        with self.assertRaises(ValueError):
            self.check()
        self.target["mismatch"] = ["rooms"]
        with self.assertRaises(ValueError):
            self.check()

    def test_missing_prior_value_is_not_a_successful_withdrawal(self):
        self.row["turns"][0]["errors"] = ["fields"]
        results = report.targets(report.plan("new")[0], [self.row])
        self.assertFalse(results[self.row["id"]]["target_pass"])

    def test_censored_timeout_is_not_free(self):
        calls = [c for row in self.data["rows"]["openai"] for t in row["turns"] for c in t["calls"]]
        timeout = next(c for c in calls if c.get("failure_code") == "timeout")
        timeout["usd"] = "0"
        with self.assertRaises(ValueError):
            self.check()

    def test_stopping_early_requires_a_reason(self):
        self.data["rows"]["anthropic"].pop()
        with self.assertRaises(ValueError):
            self.check()