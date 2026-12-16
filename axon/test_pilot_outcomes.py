"""Cost denominators, missing measurements and blind-bank label isolation."""
from copy import deepcopy
from decimal import Decimal
import json
from unittest import TestCase

from tools.pilot_outcomes import summarize


def turn(cost, *, mode="auto", quote=None, errors=()):
    return {"mode": mode, "quote_kgs": quote, "errors": list(errors), "calls": [{"usd": cost}]}


def report(rows, cases, total="0.04", *, complete=True, repeats=1):
    return summarize(rows, cases, repeats, total_usd=total, complete=complete)


class OutcomeTests(TestCase):
    def setUp(self):
        self.cases = [
            {"id": "case-a", "language": "ky", "style": "casual", "turns": [{"text": "private input"}]},
            {"id": "case-b", "language": "mixed", "style": "casual", "turns": [{}, {}]},
        ]
        self.rows = [
            {"id": "case-a", "repeat": 1, "passed": True, "finished": True,
             "turns": [turn("0.01", mode="waiting")]},
            {"id": "case-b", "repeat": 1, "passed": True, "finished": True,
             "turns": [turn("0.01", quote="500.00"), turn("0.02", quote="1000.00")]},
        ]

    def test_handoff_and_two_recalculations_are_two_scenarios_but_one_quote_scenario(self):
        data = report(self.rows, self.cases)
        overall = data["overall"]
        self.assertTrue(overall["complete"])
        self.assertEqual((overall["passed_auto"], overall["passed_expected_handoff"],
                          overall["passed_quote"], overall["passed"]), (1, 1, 1, 2))
        self.assertEqual(Decimal(overall["usd_per_scenario"]), Decimal("0.02"))
        self.assertEqual(Decimal(overall["usd_per_success"]), Decimal("0.02"))
        self.assertEqual(Decimal(overall["usd_per_quote"]), Decimal("0.04"))
        self.assertEqual(data["by_style"]["casual"], overall)
        self.assertIsNone(data["by_language"]["ky"]["usd_per_quote"])
        self.assertEqual(Decimal(data["by_language"]["mixed"]["usd_per_quote"]), Decimal("0.03"))

    def test_errors_and_retries_spend_money_but_do_not_count_as_qualified_quotes(self):
        row = self.rows[1]
        row["passed"] = False
        row["turns"][1]["errors"] = ["wrong_quote", "visible_reply"]
        row["turns"][0]["calls"].append({"usd": "0.005"})
        s = report(self.rows, self.cases, Decimal("0.045"))["overall"]
        self.assertEqual((s["observed_turns"], s["error_turns"], s["failed"], s["passed_quote"]),
                         (3, 1, 1, 0))
        self.assertEqual(Decimal(s["usd_per_success"]), Decimal("0.045"))
        self.assertEqual(Decimal(s["usd_per_scenario"]), Decimal("0.0225"))
        self.assertIsNone(s["usd_per_quote"])

    def test_no_pass_or_no_price_cannot_produce_unit_success_cost(self):
        for invalid in (None, True, "NaN", "-0.01", "unknown", "Infinity"):
            with self.subTest(invalid=invalid):
                s = report(self.rows, self.cases, invalid)["overall"]
                self.assertTrue(s["complete"])
                for key in ("total_usd", "usd_per_scenario", "usd_per_success", "usd_per_quote"):
                    self.assertIsNone(s[key])
        for row in self.rows:
            row["passed"] = False
        s = report(self.rows, self.cases)["overall"]
        self.assertIsNone(s["usd_per_success"])
        self.assertIsNone(s["usd_per_quote"])
        self.assertEqual(Decimal(s["usd_per_scenario"]), Decimal("0.02"))

    def test_stopped_and_incomplete_runs_omit_unit_costs_including_complete_subgroups(self):
        self.rows[1]["turns"].pop()
        self.rows[1]["passed"] = False
        data = report(self.rows, self.cases, total="0.02")
        self.assertEqual(data["overall"]["skipped_turns"], 1)
        self.assertEqual(data["overall"]["failed"], 1)
        for section in [data["overall"], *data["by_language"].values(), *data["by_style"].values()]:
            self.assertFalse(section["complete"])
            self.assertIsNone(section["usd_per_quote"])
            self.assertIsNone(section["usd_per_success"])
            self.assertIsNone(section["usd_per_scenario"])
        stopped = report(self.rows[:1], self.cases[:1], total="0.01", complete=False)["overall"]
        self.assertEqual(stopped["skipped_turns"], 0)
        self.assertIsNone(stopped["usd_per_success"])
        missing = report(self.rows[:1], self.cases, total="0.01")["by_language"]["mixed"]
        self.assertEqual((missing["planned"], missing["attempted"], missing["skipped_turns"]), (1, 0, 2))
        self.assertIsNone(missing["total_usd"])

    def test_repeats_require_distinct_pairs_of_case_and_repeat(self):
        rows = self.rows + [dict(row, repeat=2) for row in reversed(self.rows)]
        s = report(rows, self.cases, "0.08", repeats=2)["overall"]
        self.assertEqual((s["complete"], s["planned"], s["passed_quote"]), (True, 4, 2))
        self.assertEqual(Decimal(s["usd_per_quote"]), Decimal("0.04"))
        rows[-1]["repeat"] = 1
        s = report(rows, self.cases, "0.08", repeats=2)["overall"]
        self.assertFalse(s["complete"])
        self.assertIsNone(s["usd_per_success"])

    def test_no_language_cost_without_reconciled_per_call_costs(self):
        for wrong in (None, "0.012"):
            self.rows[1]["turns"][0]["calls"][0]["usd"] = wrong
            data = report(self.rows, self.cases)
            self.assertIsNotNone(data["overall"]["usd_per_quote"])
            for section in data["by_language"].values():
                self.assertIsNone(section["total_usd"])
                self.assertIsNone(section["usd_per_quote"])

    def test_legacy_rows_without_tags_and_untrusted_data_are_not_echoed(self):
        for case in self.cases:
            case.pop("language")
        self.cases[1]["style"] = "Private chat transcript"
        self.rows[1]["turns"][0]["explanation"] = "sensitive model answer"
        before = deepcopy((self.rows, self.cases))
        data = report(self.rows, self.cases)
        self.assertEqual(data["by_language"], {})
        self.assertIn("unlabelled", data["by_style"])
        self.assertEqual((self.rows, self.cases), before)
        encoded = json.dumps(data, allow_nan=False)
        for forbidden in ("Private chat", "sensitive model", "case-a", "500.00", "private input"):
            self.assertNotIn(forbidden, encoded)
