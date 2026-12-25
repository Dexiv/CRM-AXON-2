"""Adversarial checks for the 0.28 release report. No credentials or network."""
from copy import deepcopy
import json
from string import ascii_uppercase
from unittest import TestCase

import report28 as report
from axon.core import quote_parts


class SourceSlices(TestCase):
    def test_every_range_preserves_original_unicode_spacing_and_punctuation(self):
        tokens = "Аа Бб Өө Үү Ңң Çç 맛 한 甲 字 Тест 5 8 abc di ñ δ ç Й e Ⅵ β A B До После".split()
        self.assertEqual(len(tokens),26)
        text = " \t\n".join(tokens)
        self.assertEqual(list(quote_parts.parts(text)), list(ascii_uppercase))
        for left, label in enumerate(ascii_uppercase):
            for right in range(left, 26):
                ref = f"#{label}:{ascii_uppercase[right]}"
                reading = dict(intent="update",changes=[dict(field="x",value="A",evidence=ref)])
                result = quote_parts.expand(reading, text)
                self.assertEqual(result["changes"][0]["evidence"]," \t\n".join(tokens[left:right+1]))
                self.assertEqual(reading["changes"][0]["evidence"],ref)

    def test_no_partial_map_or_customer_supplied_label(self):
        for text in ["a " * 27, "а" * 513, "3 #A:A", "Only words #", ""]:
            self.assertFalse(quote_parts.parts(text))
        for ref in ("#A:Z","#C:A","#A:С","#B:C ", "#", "#a:c", "#A:B#C:D", "#A:A\n"):
            with self.assertRaises(ValueError):
                quote_parts.expand(dict(intent="update",changes=[dict(evidence=ref)]),"one two three")


class ReportIntegrity(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.log = json.loads((report.OUT/"trial28-first.json").read_bytes())
        cls.bank = report.cases()

    def test_live_inputs_do_not_contain_mock_replies(self):
        self.assertEqual(sum(len(case["turns"]) for case in self.bank),58)
        self.assertEqual(report.pilot.digest(self.bank),self.log["cases"])
        for case in self.bank:
            for t in case["turns"]:
                self.assertNotIn("script",t)
                if "consult" in t:
                    self.assertIn(t["locale"],("ru","ky","en"))

    def test_history_can_be_recomputed_without_reopening_the_network(self):
        saved = json.loads((report.OUT/"report28-first.json").read_bytes())
        self.assertEqual(report.report(["first"]),saved)
        for summary in saved["first"]["results"].values():
            self.assertTrue(summary["long_return"]["strict"])
            self.assertEqual(summary["staff_confirmed"],3)
            self.assertFalse(summary["complete"])
            self.assertIsNone(summary["billing"]["usd_per_success"])

    def test_unreported_mistakes_are_rejected(self):
        for patch in ({"asked":"already_answered"},{"mismatch":["check_in"]},
                      {"quote_kgs":"9.00"},{"mode":"waiting"},{"ms":-1}):
            t = self.log["rows"]["openai"][0]["turns"][0]
            with self.subTest(keys=list(patch)), self.assertRaises(ValueError):
                report.check_trace(self.bank[0]["turns"][0],t | patch)

    def test_paid_attempts_cannot_disappear_from_the_ledger(self):
        original = self.log["rows"]["anthropic"][:1]
        for change in (dict(usd="0"), dict(wire_bytes=0), dict(ms=-5), dict(resolved_model="changed")):
            rows = deepcopy(original)
            rows[0]["turns"][0]["calls"][0].update(change)
            with self.subTest(keys=list(change)), self.assertRaises(ValueError):
                report.audit("anthropic", self.log, rows, self.bank)
