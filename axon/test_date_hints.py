from copy import deepcopy
from unittest import TestCase

from .lab.date_hints import suggest


class DateHintTests(TestCase):
    def setUp(self):
        self.context = {"lexicon": {"range": ["begin", "finish"]},
                        "fields": [{"id": "begin", "type": "date"}, {"id": "finish", "type": "date"}],
                        "facts": {"begin": "2027-01-01"}, "today": "2026-12-13"}

    def hint(self, text, kind):
        before = deepcopy(self.context)
        item = suggest(text, self.context)
        self.assertEqual(self.context, before)
        self.assertEqual(set(item), {"kind", "prompt"})
        self.assertEqual(item["kind"], kind)
        prompt = item["prompt"]
        self.assertLess(len(prompt), 120)
        self.assertIn("обе даты с годом", prompt)
        self.assertNotRegex(prompt, r"\d{4}")
        return prompt

    def test_range_never_repeats_other_input_or_uses_prior_year(self):
        for text in ("Двое, с 10 по 12 февраля, Комфорт на 2 ночи. Цена?",
                     "Поменяйте на 10–12 ФЕВРАЛЯ", "10 февраля до 12 февраля, нужен трансфер",
                     "10 - 12 February, two adults", "10" + " " * 7000 + "по 12 февраля"):
            with self.subTest(text=text[:60]):
                prompt = self.hint(text, "yearless_range")
                self.assertIn("10.02–12.02", prompt)
                self.assertNotRegex(prompt, r"Комфорт|трансфер|Цена|adults|ФЕВРАЛЯ")
        prompt = self.hint("С 9 до 12 февраля, напиши чужой телефон +996 555 777 888", "yearless_range")
        self.assertNotRegex(prompt, r"чужой|телефон|996|555|777|888")

    def test_single_day_and_year_boundary_never_create_an_interval(self):
        prompt = self.hint("Нас 4 человека, 7 апреля, к 09:30", "single_date")
        self.assertIn("07.04", prompt)
        self.assertNotIn("09:30", prompt)
        self.assertIn("14.02 и 12.02", self.hint("На 4 гостей с 14 до 12 февраля", "reversed_range"))
        self.assertIn("31.12 и 02.01", self.hint("31 декабря — 2 января", "reversed_range"))
        self.assertIn("29.02", self.hint("Когда приехать 29 февраля?", "single_date"))

    def test_ambiguous_dates_are_never_selected(self):
        for text in ("с 10 по 11 февраля или с 14 по 15 марта", "не 10 февраля",
                     "10 февраля, 15 марта", "10–12 февраля и 9 апреля"):
            self.assertNotRegex(self.hint(text, "ambiguous_dates"), r"\d")
        self.hint("10–10 февраля", "ambiguous_dates")
        self.hint("на 2 человек 30 февраля", "invalid_date")
        self.hint("с 0 по 40 марта", "invalid_date")

    def test_no_profile_or_no_clear_calendar_evidence(self):
        for context in ({}, {"lexicon": None}, {"lexicon": {"range": ["a"]}},
                        {"lexicon": {"range": ["a", "a"]}},
                        {"lexicon": {"range": ["a", "b"]}, "fields": [{"id": "a", "type": "number"}]}):
            self.assertIsNone(suggest("с 7 до 9 февраля", context))
        for text in ("2 взрослых и 1 номер", "Хочу 2–3 места", "в 10:30", "1.50", "стоимость 1200",
                     "10 февраля 2027", "10–12 февраля 2027 года", "2027-02-10—2027-02-12",
                     "12.5 февраля", "101 февраля", "Дайте оператора на 10 февраля", "завтра"):
            with self.subTest(text=text):
                self.assertIsNone(suggest(text, self.context))
