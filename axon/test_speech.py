"""Synthetic requests only. No model, clock, database or network required."""
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from architecture.profiles.validator import load_profile
from .lab.speech import parse
from .lab.vocabulary import language


PROFILES = Path(__file__).resolve().parents[1] / "architecture" / "profiles"
STAY = {"adults": 2, "rooms": 1, "children_ages": "none"}
DATES = {"check_in": "2027-02-10", "check_out": "2027-02-12"}


class SpeechTests(TestCase):
    def setUp(self):
        self.hotel = load_profile(PROFILES / "hotel.json")
        self.sport = load_profile(PROFILES / "sport.json")

    def read(self, text, profile=None, **changes):
        profile = profile or self.hotel
        vocabulary = language(profile) | changes
        before = deepcopy((profile, vocabulary))
        result = parse(text, profile["fields"], vocabulary)
        self.assertEqual(before, (profile, vocabulary))
        if result:
            self.assertEqual(set(result), {"patch", "spans", "dates"})
            self.assertEqual(result["patch"].keys(), result["spans"].keys())
            stop = 0
            for start, end in sorted(result["spans"].values()):
                self.assertTrue(stop <= start < end <= len(text))
                stop = end
        return result

    def test_many_questions_compact_units_and_original_unicode_evidence(self):
        text = ("  Здравствуйте! Подскажите, пожалуйста, есть ли свободные номера "
                "с 10 по 12 февр. 2027, 2взр., 1ном., без детей? И сколько стоит? Спасибо!")
        result = self.read(text)
        self.assertEqual(result["patch"], STAY | DATES)
        self.assertIsNone(result["dates"])
        self.assertEqual({k: text[slice(*v)] for k, v in result["spans"].items()}, {
            "check_in": "10", "check_out": "12 февр. 2027", "adults": "2",
            "rooms": "1", "children_ages": "без детей"})

    def test_unresolved_year_and_explicit_occupancy(self):
        for text in ("Добрый день! С 10 по 12 фев. 2 взр., 1 ном., детей нет. Есть места? И сколько стоит?",
                     "Подскажите, с 10 по 12 февраля, 1 номер, двое взрослых, нет детей. Есть? Сколько?",
                     "Сколько стоит с 10 по 12 февраля для двоих взрослых, один номер, без детей?",
                     "Доброе утро, есть ли у вас свободный номер 10–12 февр., 2 взрослых, 1 номер, без детей?"):
            with self.subTest(text=text):
                item = self.read(text)
                self.assertEqual(item["patch"], STAY)
                self.assertEqual(item["dates"], {"month": 2, "days": [10, 12], "keys": ["check_in", "check_out"]})
        self.assertEqual(self.read("Подскажите цену на 2 номера, пожалуйста?")["patch"], {"rooms": 2})
        self.assertEqual(self.read("Сколько стоят 2 номера, нет детей, 4 взрослых?")["patch"],
                         {"rooms": 2, "children_ages": "none", "adults": 4})

    def test_expanded_months_and_name_keep_evidence_across_multiple_edits(self):
        text = "С 10 фев. 2027 по 12 фев. 2027, 2взр, один номер Twin, детей нет. Цена и наличие?"
        item = self.read(text)
        self.assertEqual(item["patch"], STAY | DATES | {"category": "Twin"})
        for key, evidence in (("check_in", "10 фев. 2027"), ("check_out", "12 фев. 2027"),
                              ("category", "Twin"), ("children_ages", "детей нет")):
            self.assertEqual(text[slice(*item["spans"][key])], evidence)

    def test_sport_partial_fields_only_when_authorized(self):
        for text in ("Подскажите, йога на двоих 10 февраля в 9 утра, места и цена?",
                     "Есть ли свободные места на йогу 10 фев. в 18:00 для 2 чел.? Сколько стоит?"):
            with self.subTest(text=text):
                result = self.read(text, self.sport)
                self.assertEqual(result["patch"], {"service": "yoga", "participants": 2})
                self.assertIsNone(result["dates"])
                self.assertIsNone(self.read(text, self.sport, partial_dates=False))
        text = "Здравствуйте, сколько стоит абонемент на йогу для 2чел.?"
        result = self.read(text, self.sport)
        self.assertEqual(result["patch"], {"service": "yoga", "kind": "membership", "participants": 2})
        self.assertEqual(text[slice(*result["spans"]["participants"])], "2")
        self.assertEqual(self.read("Плавание, 2участн., есть места? Сколько стоит?", self.sport)["patch"],
                         {"service": "swimming", "participants": 2})

    def test_extra_requests_ambiguities_and_unknown_choices_are_not_ignored(self):
        for text in ("Здравствуйте! Сколько стоит Стандарт с 10 по 12 февраля?",
                     "Сколько стоит номер на двоих с 10 по 12 февраля?",
                     "Есть ли номер для двух человек?", "На 2 гостей, 1 номер. Цена?",
                     "2 взрослых, если свободно, один номер, цена?", "Есть ли 1 номер или 2 номера?",
                     "2 взрослых? 3 взрослых? Сколько?", "Взрослые: 2? Сколько стоит?",
                     "Сколько стоит не один номер, а два?",
                     "Сколько стоит 2 взрослых, возможно 3?", "Сколько стоит 2 взрослых с завтраком?",
                     "Дешевле Twin или Family? Сколько стоит 1 номер?", "Сколько стоит Twin со скидкой?",
                     "1 номер, нет детей, но ребёнку 5 лет. Есть места?", "Сколько стоит 1 номер? Верните деньги",
                     "Подскажите, сколько стоит 1 номер? Позовите оператора!", "2 взрослых?",
                     "Сколько стоит с 28 по 29 фев. 2027?", "31 дек. — 2 янв. 2027, сколько стоит?",
                     "Сколько стоит 1 номер? Есть трансфер?", "Какой номер лучше? Есть ли 2 номера?",
                     "Сколько стоит 10–12 февраля? Или 12–14 марта?", "Пожалуйста, 2 взр., цена 2500?",
                     "Сколько стоит с 10 по 12 февраля? Нужна скидка", "2 взрослых " + " " * 8000):
            with self.subTest(text=text[:80]):
                self.assertIsNone(self.read(text))
        for text in ("Сколько стоит абонемент на йогу 10 февраля для двоих?",
                     "Есть ли занятие по йоге в 09:00, 2 участника?", "Сколько стоит теннис для 2 чел.?",
                     "Йога или плавание, 2 участника, есть места?", "Сколько стоит абонемент на 8 занятий?",
                     "Йога на двоих, только у конкретного тренера. Цена?"):
            with self.subTest(text=text):
                self.assertIsNone(self.read(text, self.sport))

    def test_numbers_are_not_rates_prices_or_substrings(self):
        for body in ("2 взрослых на номер, 2 номера", "2взр. на номер", "2 взрослых, на номер",
                     "2взр.на номер", "по 2 взр. на 2 ном.", "2 взр./номер", "2–3взр.", "2.5взр.",
                     "$2взр.", "−2взр.", "-2взр.", "+2взр.", "2% взрослых", ".2 взрослых",
                     "2 взрослых, 2взр.", "1200 сом за 2взр.", "2взр. на каждый номер"):
            with self.subTest(body=body):
                self.assertIsNone(self.read("Сколько стоит " + body + "?"))
