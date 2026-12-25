"""Offline checks of the 0.31 contract, immutable case bank and refusal evidence."""
from copy import deepcopy
import json
from unittest import TestCase

import pilot31 as run
import review31


class Contract(TestCase):
    def test_historical_plan_and_public_bank(self):
        meta = json.loads(run.LOCK.read_bytes())
        self.assertEqual(meta, dict(run.plan(),code=meta["code"]))
        self.assertTrue(run.frozen(meta["code"]))
        offline = run.suite(True)
        wire = run.suite()
        self.assertEqual(len(wire), 10)
        self.assertEqual(meta["max_calls"], 135)
        self.assertEqual(sum(len(c["turns"]) for c in wire[:run.NEW]), 23)
        for case in offline:
            for t in case["turns"]:
                self.assertTrue(t.pop("script"))
        self.assertEqual(offline, wire)
        self.assertEqual(wire[6]["turns"], wire[8]["turns"])
        self.assertNotEqual(wire[6]["id"], wire[8]["id"])

    def test_boundary_requires_refusal_then_two_distinct_additions_then_voluntary_answer(self):
        short, long = [case["turns"] for case in run.suite() if case["id"] in run.UNKNOWN[1:]]
        self.assertEqual(long[:2], short[:2])
        self.assertNotEqual(short[2]["text"], long[2]["text"])
        self.assertEqual(long[2]["facts"], long[1]["facts"])
        for t in long[2:5]:
            self.assertNotIn("children_ages", t["facts"])
            self.assertFalse(t["ask"])
            self.assertNotIn("quote_kgs", t)
        for i, field in enumerate(("rooms", "category", "children_ages"), 3):
            self.assertEqual(long[i]["facts"].keys() - long[i-1]["facts"].keys(), {field})
        self.assertEqual(long[-1]["facts"], short[-1]["facts"])
        self.assertEqual(long[-1]["quote_kgs"], "10000.00")

    def test_refusal_is_not_inferred_from_a_pause(self):
        row = dict(id=run.UNKNOWN[-1], turns=[dict(step=3, checks=[], mode="auto", mismatch=[],
                   quote_kgs=None, interpretation="pause", calls=[dict(status="ok",verification=False)])])
        def refusal():
            return run.additional([row])["negative_controls"][row["id"]]["confirmed_refusal"]
        self.assertFalse(refusal())
        t = row["turns"][0]
        t["checks"] = [dict(code="topic_check"), dict(code="topic_withheld")]
        with self.assertRaises(ValueError):
            refusal()
        t["calls"].append(dict(status="ok", verification=True))
        self.assertTrue(refusal())
        t["calls"][-1]["status"] = "timeout"
        with self.assertRaises(ValueError):
            refusal()

    def test_no_false_confirmation_after_abstention(self):
        t = dict(step=3, checks=[dict(code=c) for c in (
            "statement_check","candidate_reported","statement_abstained")],
            calls=[dict(status="ok", verification=i>0) for i in range(3)])
        row = dict(id="hotel_28_b", turns=[t])
        self.assertNotIn("statement_verified",run.additional([row])["decisions"])
        copy = deepcopy(row)
        copy["turns"][0]["checks"][-1]["code"] = "statement_withheld"
        with self.assertRaises(ValueError):
            run.additional([copy])

    def test_confirmation_belongs_to_the_exact_field_and_phase(self):
        t = dict(checks=[dict(code="topic_check", phase="verification", fields=[]),
                         dict(code="topic_withheld", phase="verification", fields=["children_ages"])],
                 calls=[dict(status="ok", verification=i>0) for i in range(2)],
                 interpretation="pause", errors=[], mode="auto", stage="intake", mismatch=[],
                 asked=None, quote_kgs=None)
        self.assertTrue(review31.observed(t))
        for edit in ({"phase":"primary"}, {"fields":["rooms"]}, {"fields":[]}):
            bad = deepcopy(t)
            bad["checks"][1].update(edit)
            self.assertFalse(review31.observed(bad))
        for edit in ({"asked":"children_ages"}, {"quote_kgs":"1"}, {"errors":["visible_reply"]}):
            self.assertFalse(review31.observed(dict(t, **edit)))

    def test_report_is_reproducible_when_recorded(self):
        if not run.SUMMARY.exists():
            self.skipTest("live report not recorded")
        report = run.report()
        self.assertEqual(json.loads(run.SUMMARY.read_bytes()), report)
        data = json.loads(run.TRIAL.read_bytes())
        self.assertEqual(report["code"], data["code"])
        for name, result in report["results"].items():
            rows = data["rows"][name]
            self.assertEqual(result["billing"]["calls"],
                             sum(len(t["calls"]) for row in rows for t in row["turns"]))
            self.assertEqual(result["new"]["staff_planned"], 1)
            self.assertEqual(result["controls"]["staff_planned"], 0)
            self.assertEqual(result["new"]["planned_turns"], 23)
            self.assertEqual(result["controls"]["planned_turns"], 22)
