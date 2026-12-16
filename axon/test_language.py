"""Natural-language evidence tests on synthetic utterances, without a model or database."""
from datetime import date
from pathlib import Path
from unittest import TestCase

from architecture.profiles.validator import load_profile
from .lab.language import extract
from .lab.vocabulary import language


PROFILES = Path(__file__).resolve().parents[1] / "architecture" / "profiles"
TODAY = date(2026, 12, 13)


class LanguageTests(TestCase):
    def setUp(self):
        self.hotel = load_profile(PROFILES / "hotel.json")
        self.sport = load_profile(PROFILES / "sport.json")

    def facts(self, text, profile=None):
        profile = profile or self.hotel
        changes = extract(text, profile["fields"], language(profile), TODAY)
        return {c["field"]: c["value"] for c in changes}

    def test_hotel_entire_request_exact_unicode_spans(self):
        text = ("Добрый день! Хочу номер с 31 декабря 2026 по 2 января 2027, "
                "двое взрослых, один номер, без  детей, Твин.")
        changes = extract(text, self.hotel["fields"], language(self.hotel), TODAY)
        self.assertEqual([(c["field"], c["value"], text[slice(*c["span"])]) for c in changes], [
            ("check_in", "2026-12-31", "31 декабря 2026"),
            ("check_out", "2027-01-02", "2 января 2027"),
            ("adults", 2, "двое"), ("rooms", 1, "один"),
            ("children_ages", "none", "без  детей"), ("category", "Twin", "Твин"),
        ])

    def test_dates_do_not_supply_counts_or_infer_a_year(self):
        for text in ("Заезд: 31.12.2026; выезд: 02.01.2027", "2026-12-31—2027-01-02",
                     "с 31.12.2026 — 02.01.2027", "from 31 December 2026 to 2 January 2027"):
            with self.subTest(text=text):
                self.assertEqual(self.facts(text), {"check_in": "2026-12-31", "check_out": "2027-01-02"})
        self.assertEqual(self.facts("заезд 29.02.2024"), {"check_in": "2024-02-29"})
        self.assertEqual(self.facts("выезд 2 января 2027"), {"check_out": "2027-01-02"})
        for text in ("с 31 декабря по 2 января 2027", "с 2027-02-29 по 2027-03-01", "с 1.2.26",
                     "01/02/2027", "31.12.2026", "с 2 января", "завтра", "31.12.2026 взрослых",
                     "2026-12-31-2 номера", "с 2026-12-31 по 01.01.2027 и выезд 02.01.2027"):
            with self.subTest(text=text):
                self.assertEqual(self.facts(text), {})

    def test_short_corrections_and_no_implicit_headcount(self):
        self.assertEqual(self.facts("Теперь трое взрослых"), {"adults": 3})
        self.assertEqual(self.facts("Едут 4 взрослых, нужно 2 номера"), {"adults": 4, "rooms": 2})
        self.assertEqual(self.facts("Детей нет, НОМЕРОВ 2"), {"children_ages": "none", "rooms": 2})
        self.assertEqual(self.facts("Хочу номер для двух взрослых"), {"adults": 2})
        self.assertEqual(self.facts("1 room, 2 adults, no children"),
                         {"rooms": 1, "adults": 2, "children_ages": "none"})
        self.assertEqual(self.facts("2 человека"), {})

    def test_no_partial_parse_or_substring_from_numbers(self):
        for text in ("-2 взрослых", "+2 взрослых", ".2 взрослых", "2,5 взрослых", "2.5 взрослых",
                     "2–3 взрослых", "2% взрослых", "2 000 взрослых", "взрослых 2,5 номера",
                     "два или три взрослых", "не два взрослых", "Если 2 взрослых?", "1 номер, 7 номеров",
                     "1 номер, 13 взрослых", "2 взрослых, 2 взрослых", "2 взрослых, 1 ребёнок",
                     "2 взрослых, цена 10", "скидка: 3 номера", "2 взрослых, контакт +12345",
                     "2 взрослых, потом 3", "2взрослых", "корпус2 взрослых", "Twin или Double",
                     "FamilyXYZ", "2 взрослых, не надо номер", "а" * 8000):
            with self.subTest(text=text):
                self.assertEqual(self.facts(text), {})

    def test_sport_and_hotel_vocabulary_never_mix(self):
        self.assertEqual(self.facts("Нужен абонемент на йогу для двоих участников", self.sport),
                         {"kind": "membership", "service": "yoga", "participants": 2})
        self.assertEqual(self.facts("Запишите на занятие по плаванию, нас двое", self.sport),
                         {"kind": "class", "service": "swimming", "participants": 2})
        self.assertEqual(self.facts("2 человека", self.sport), {"participants": 2})
        for text in ("йога и плавание", "абонемент на 9 участников", "1 номер", "йогу, 1 номер",
                     "йога для 2", "йога, 2 взрослых", "2 занятия", "тренировку завтра"):
            with self.subTest(text=text):
                self.assertEqual(self.facts(text, self.sport), {})
        self.assertEqual(self.facts("2 взрослых, йога"), {})

    def test_initial_participants_and_service_never_come_from_the_calendar(self):
        text = "Хочу йогу 10 февраля в 18:00, один человек."
        self.assertEqual(self.facts(text, self.sport), {"service": "yoga", "participants": 1})
        self.assertEqual(self.facts("Плавание на двоих к 9 утра.", self.sport),
                         {"service": "swimming", "participants": 2})
        self.assertEqual(self.facts("Йога 2 февраля в 7 утра", self.sport), {"service": "yoga"})
        disabled = {**language(self.sport), "partial_dates": False}
        self.assertEqual(extract(text, self.sport["fields"], disabled, TODAY), [])
        for text in ("абонемент на йогу, 2 человека, 10 февраля", "Йога 2 февраля, 3 марта",
                     "на занятие в 19:00", "Йога 30 февраля", "Йога в 09:10 к 10 утра",
                     "Йога в 24:00", "Йога 2 февраля 2027", "2 февраля в 9 утра"):
            with self.subTest(text=text):
                self.assertEqual(self.facts(text, self.sport), {})

    def test_allowed_values_and_filtered_fields_remain_authoritative(self):
        lexicon = language(self.hotel)
        fields = [f for f in self.hotel["fields"] if f["id"] != "rooms"]
        self.assertEqual(extract("2 взрослых, 1 номер", fields, lexicon, TODAY), [])
        next(f for f in fields if f["id"] == "category")["values"] = ["Double"]
        self.assertEqual(extract("2 взрослых, Twin", fields, lexicon, TODAY), [])
        self.assertEqual(extract("1 номер", fields, {}, TODAY), [])

    def test_reusable_grammar_escapes_literals_and_rejects_competing_units(self):
        fields = [{"id": key, "type": "number", "min": 1, "max": 20} for key in ("pens", "pads")]
        lexicon = {"fields": {"pens": {"units": ["ручки", "шт."]}, "pads": {"units": ["шт."]}}}
        self.assertEqual(extract("2 ручки", fields, lexicon, TODAY),
                         [{"field": "pens", "value": 2, "span": [0, 1]}])
        self.assertEqual(extract("2 шт.", fields, lexicon, TODAY), [])
        self.assertEqual(extract("2 штX", fields[:1], lexicon, TODAY), [])
