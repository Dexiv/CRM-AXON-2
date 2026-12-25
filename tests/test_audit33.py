"""Lifecycle evidence and its separation from model inference."""
from copy import deepcopy
import json
from unittest import TestCase

import pilot33 as run
import review33


class Evidence(TestCase):
    def setUp(self):
        self.meta = json.loads(run.LOCK.read_bytes())
        self.record = json.loads(run.OFFLINE.read_bytes())
        self.bank = run.suite()

    def test_matching_plan_and_separate_scripts(self):
        self.assertEqual(self.meta, dict(run.plan(), code=self.meta["code"]))
        self.assertTrue(all("script" not in t for c in self.bank for t in c["turns"]))
        self.assertTrue(all("script" in t for c in run.suite(True) for t in c["turns"]))
        review33.check(self.record, self.meta, self.bank)

    def test_offline_cannot_be_counted_as_live(self):
        for change in (dict(mode="live"), dict(external_calls=1), dict(plan="modified"),
                       dict(code="old"), dict(source="different")):
            with self.assertRaises(ValueError):
                review33.check(self.record | change, self.meta, self.bank)

    def test_reject_duplicate_or_missing_transition(self):
        for change in (dict(writes=2), dict(lookups=0), dict(duplicate=False),
                       dict(states=["succeeded"]), dict(stale_rejected=0), dict(lookups=True)):
            record = deepcopy(self.record)
            record["results"]["openai"][0].update(change)
            with self.assertRaises(ValueError):
                review33.check(record, self.meta, self.bank)

    def test_earlier_live_controls_are_identified_by_original_build(self):
        prior = review33.historical(self.bank)
        self.assertNotEqual(self.record["code"], prior["code"])
        self.assertEqual(prior["version"], "0.32")
        for panel in prior["controls_only"].values():
            self.assertEqual(set(panel["strict_by_case"]), set(run.CONTROLS))
            self.assertGreater(panel["billing"]["calls"], 0)
