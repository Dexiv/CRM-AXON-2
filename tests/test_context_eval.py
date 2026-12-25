"""Offline checks for the rehearsal grader. No database or provider required."""
from unittest import TestCase
from unittest.mock import Mock, patch

from tools.context_eval import BASELINE, CURRENT_PROFILES, check_profiles, grade_step, read_suite


class ContextProfileTests(TestCase):
    def setUp(self):
        from axon.core import process
        from axon.extensions import sales

        self.suite, self.old = read_suite()
        self.configs = {"general": process.template("general", "general"),
                        "hotel": sales.template("hotel", "hotel"), "sport": sales.template("sport", "sport")}
        self.client = Mock()
        self.client.get.side_effect = self.get_draft

    def get_draft(self, url):
        response = Mock()
        response.json.return_value = dict(revision=2, config=self.configs[url.rsplit("/", 1)[1]])
        return response

    def test_current_templates_and_archived_hotel_are_distinct(self):
        from axon.core.common import digest

        check_profiles(self.client, "/api/lab", self.suite)
        self.assertEqual(self.client.get.call_count, 3)
        self.assertNotEqual(CURRENT_PROFILES["hotel"], self.old["profiles"]["hotel"])
        # The old hotel did not have a separate total guest count.
        fields = self.configs["hotel"]["profile"]["fields"]
        fields[:] = [field for field in fields if field["id"] != "guest_count"]
        self.assertEqual(digest(self.configs["hotel"]), self.old["profiles"]["hotel"])
        with self.assertRaisesRegex(ValueError, "profile: hotel"):
            check_profiles(self.client, "/api/lab", self.suite)

    def test_catalog_change_rejected_before_grading(self):
        self.configs["sport"]["catalog"]["yoga-class"]["unit"] = "550.00"
        with self.assertRaisesRegex(ValueError, "profile: sport"):
            check_profiles(self.client, "/api/lab", self.suite)

    def test_relabelling_archive_is_rejected_even_with_same_code_and_cases(self):
        altered = BASELINE.read_bytes().replace(self.old["profiles"]["hotel"].encode(),
                                                CURRENT_PROFILES["hotel"].encode())
        with patch("tools.context_eval.BASELINE") as archive:
            archive.read_bytes.return_value = altered
            with self.assertRaisesRegex(ValueError, "baseline changed"):
                read_suite()


class ContextGradeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        suite, _ = read_suite()
        cls.faq = suite["faq"]
        cls.pending, cls.quoted = suite["cases"]["q_year"]["expected"]

    def grade(self, reply, rule=None, **changes):
        rule = rule or self.quoted
        row = dict(fields=rule["facts"], reply=reply, mode="auto", reason=None, knowledge=None,
                   awaiting_year=rule.get("year", False), stage="intake", calculation=None)
        if "quote" in rule:
            rate, total = rule["quote"]
            row.update(stage="offered", calculation=dict(rate_id=rate, total=total, currency="KGS",
                                                        simulation=True))
        return grade_step(row | changes, rule, self.faq)

    def test_whole_price_and_localized_formatting(self):
        for reply in ("10000.00 KGS", "Итого 10 000 KGS.", "Всего 10\u00a0000,00 сомов.",
                      "Жалпы баасы — 10\u202f000 сом.", "Total for the stay — 10 000 kgs."):
            with self.subTest(reply=reply):
                self.assertEqual(self.grade(reply), [])
        fractional = dict(self.quoted, quote=["rate-a", "10000.50"])
        self.assertEqual(self.grade("Итого 10 000,5 KGS", fractional), [])
        self.assertEqual(self.grade("Итого 10 000,51 KGS", fractional), ["quote"])

    def test_no_matching_numeric_suffix_or_wrong_currency(self):
        for reply in ("110000.00 KGS", "1 010 000 KGS", "0.10000.00 KGS", "11 10000.00 KGS",
                      "10000.001 KGS", "-10000.00 KGS", "10000.00 KGSX", "10 000 USD"):
            with self.subTest(reply=reply):
                self.assertEqual(self.grade(reply), ["quote"])

    def test_total_is_separate_from_unit_price_and_evidence(self):
        self.assertEqual(self.grade("За ночь — 5 000 KGS. Итого 10 000 KGS."), [])
        self.assertEqual(self.grade("За ночь — 10 000 KGS. Итого 20 000 KGS."), ["quote"])
        self.assertEqual(self.grade("10 000 KGS или 20 000 KGS"), ["quote"])
        self.assertEqual(self.grade("Итого 10 000 KGS.", calculation=None), ["quote"])

    def test_unrequested_prices_but_not_dates_or_currency_names(self):
        for reply in ("10000 сом", "10 000,00 сома", "10000.00 KGS", "10\u202f000 kgs"):
            with self.subTest(reply=reply):
                self.assertEqual(self.grade(reply, self.pending), ["unexpected_quote"])
        self.assertEqual(self.grade("Валюта — KGS. Для 10–12 февраля укажите год.", self.pending), [])

    def test_year_is_a_boolean_and_clears_after_resolution(self):
        self.assertEqual(self.grade("Какой год?", self.pending, awaiting_year=False), ["year_context"])
        self.assertEqual(self.grade("Какой год?", self.pending, awaiting_year=1), ["year_context"])
        self.assertEqual(self.grade("10 000 KGS", awaiting_year=True), ["year_context"])
        self.assertEqual(self.grade("10 000 KGS", dict(self.quoted, year=False)), [])
