"""End-to-end evidence for the deterministic parser, independent of persistence."""
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from architecture.profiles.validator import load_profile
from .lab.fragments import parse
from .lab.vocabulary import language


PROFILES = Path(__file__).resolve().parents[1] / "architecture" / "profiles"
STAY = {"adults": 2, "rooms": 1, "children_ages": "none"}
DATES = {"check_in": "2027-02-10", "check_out": "2027-02-12"}


class FragmentTests(TestCase):
    def setUp(self):
        self.hotel = load_profile(PROFILES / "hotel.json")
        self.sport = load_profile(PROFILES / "sport.json")

    def read(self, text, profile=None):
        profile = profile or self.hotel
        lexicon = language(profile)
        before = deepcopy((profile, lexicon))
        result = parse(text, profile["fields"], lexicon)
        self.assertEqual((profile, lexicon), before)
        if result:
            self.assertEqual(set(result), {"patch", "spans", "dates"})
            self.assertEqual(result["patch"].keys(), result["spans"].keys())
            previous = 0
            for start, end in sorted(result["spans"].values()):
                self.assertTrue(previous <= start < end <= len(text))
                previous = end
        return result

    def test_distributed_quantities_never_become_totals(self):
        for distribution in ("2 взрослых на номер", "2 взрослых на каждый номер",
                             "2 взрослых в каждом номере", "2 adults per room", "по 2 взрослых"):
            with self.subTest(distribution=distribution):
                self.assertIsNone(self.read(f"10–12 февраля, {distribution}, 2 номера, без детей"))

    def test_price_questions_keep_facts_and_provisional_range_separate(self):
        for text, month, days in [
            ("Сколько стоит с 10 по 12 февраля для двоих взрослых, один номер, без детей?", 2, [10, 12]),
            ("Подскажите стоимость с 11 по 14 апреля, 2 взрослых, один номер, без детей?", 4, [11, 14]),
            ("Добрый день! Есть ли 1 номер с 11 по 14 апреля для 2 взрослых, детей нет?", 4, [11, 14]),
            ("2 взрослых, с 10 февраля до 12 февраля, нет детей, 1 номер. Сколько стоит?", 2, [10, 12]),
            ("Поменяйте даты на 10–12 февраля, двое взрослых, один номер, без детей", 2, [10, 12]),
        ]:
            with self.subTest(text=text):
                result = self.read(text)
                self.assertEqual(result["dates"], {"month": month, "days": days,
                                                   "keys": ["check_in", "check_out"]})
                self.assertEqual(result["patch"], STAY)
                self.assertIn(text[slice(*result["spans"]["adults"])], ("двоих", "двое", "2"))
        self.assertEqual(self.read("10–12 февраля")["patch"], {})

    def test_shared_year_applies_only_to_one_named_month(self):
        text = "С 10 по 12 февраля 2027, двое взрослых, один номер, без детей"
        item = self.read(text)
        self.assertEqual(item["patch"], STAY | DATES)
        self.assertIsNone(item["dates"])
        self.assertEqual({k: text[slice(*v)] for k, v in item["spans"].items()}, {
            "check_in": "10", "check_out": "12 февраля 2027", "adults": "двое",
            "rooms": "один", "children_ages": "без детей"})
        for text in ("10–12 февраля 2027 г.", "с 10 февраля до 12 февраля 2027 года",
                     "Перенесите на 10–12 февраля 2027",
                     "Сколько стоит с 10 по 12 февраля 2027?", "10–12 February 2027"):
            self.assertEqual(self.read(text)["patch"], DATES)

    def test_explicit_dates_and_original_offsets_with_and_without_leading_spaces(self):
        for pair in ("10.02.2027 — 12.02.2027", "2027-02-10—2027-02-12",
                     "с 10 февраля 2027 по 12 февраля 2027"):
            for prefix in ("", "  ", "Добрый день! "):
                text = prefix + f"Сколько стоит {pair}, 2 взрослых, 1 номер Twin, без детей?"
                with self.subTest(text=text):
                    result = self.read(text)
                    self.assertEqual(result["patch"], DATES | STAY | {"category": "Twin"})
                    start = text.index("2 взрослых")
                    self.assertEqual(result["spans"]["adults"], [start, start + 1])
                    self.assertIsNone(result["dates"])
        text = "2 взрослых, 1 номер, без детей, 10–12 февраля 2027"
        self.assertEqual(self.read(text)["spans"]["adults"], [0, 1])

    def test_do_not_guess_dates_or_interpret_day_as_a_quantity(self):
        for text in ("31 декабря по 2 января 2027", "31 декабря по 2 января", "10–10 февраля",
                     "28–29 февраля 2027", "29–30 февраля", "12–10 февраля", "с 10 по 13 мая года",
                     "2 взрослых с 10 по 12", "с 2 февраля", "с 10 по 12 февраля и 11–13 марта",
                     "с 10 по 12 февраля, выезд 2027-03-04", "2 с 10 по 12 февраля взрослых",
                     "с 2027-02-12 по 2027-02-10", "2027-02-30 по 2027-03-02"):
            with self.subTest(text=text):
                self.assertIsNone(self.read(text))
        self.assertEqual(self.read("28–29 февраля")["dates"]["days"], [28, 29])
        self.assertEqual(self.read("28–29 февраля 2028")["patch"]["check_out"], "2028-02-29")
        self.assertEqual(self.read("31.12.2026 — 02.01.2027")["patch"]["check_out"], "2027-01-02")

    def test_unknown_conditions_and_ambiguity_abort_the_whole_utterance(self):
        for text in ("на двоих с 10 по 12 февраля", "Сколько стоит Стандарт с 10 по 12 февраля?",
                     "Сколько стоит с 10 по 12 февраля для двух взрослых, с завтраком?",
                     "Сколько стоит с 10 по 12 февраля, ребёнку 6 лет?", "Два взрослых?",
                     "с 10 по 12 февраля, 2 или 3 взрослых", "если 2 взрослых, 10–12 марта",
                     "1 номер, 10–12 марта, 2 номера", "исправьте: 2 взрослых, но не 3",
                     "2 взрослых, 10–12 марта, скидка 30%", "2 взрослых, цена 2",
                     "2 взрослых, 10–12 марта, оператор", "Попросите менеджера, 2 взрослых",
                     "с 10 по 12 февраля, 1 номер, 8 555 000 000", "Подтвердите 2 номера",
                     "взрослых 2,5 номера", "2-3 взрослых", "$2 взрослых", "–2 взрослых",
                     "13 взрослых, 1 номер", "дата 2 взрослых", "10–12 февраля, 2 взрослых? 1 номер",
                     "2 взрослых, " + "а" * 8000):
            with self.subTest(text=text[:80]):
                self.assertIsNone(self.read(text))

    def test_sport_queries_do_not_silently_discard_dates_slots_or_conditions(self):
        for text, expected in [
            ("Сколько стоит абонемент на йогу на двоих?",
             {"service": "yoga", "kind": "membership", "participants": 2}),
            ("Есть ли места на занятие по плаванию, нас двое?",
             {"service": "swimming", "kind": "class", "participants": 2}),
            ("Йога для 3 участников, сколько стоит?", {"service": "yoga", "participants": 3}),
        ]:
            self.assertEqual(self.read(text, self.sport)["patch"], expected)
        for text in ("Сколько стоит йога на двоих 10 февраля?", "Йога на двоих в 9 утра",
                     "Йога на двоих slot-1", "Йога либо плавание на двоих",
                     "Йога с тренером на двоих", "абонемент на 8 занятий йогой",
                     "Йога на одного, нас трое", "плавание для 9 участников"):
            self.assertIsNone(self.read(text, self.sport))

    def test_alias_and_unit_collisions_and_public_field_boundary(self):
        choice = {"id": "tone", "type": "choice", "values": ["light", "dark"]}
        second = {**choice, "id": "color"}
        terms = {"aliases": {"светлый": "light"}}
        lexicon = {"fields": {"tone": terms, "color": terms}, "fillers": ["светлый"]}
        self.assertIsNone(parse("светлый", [choice, second], lexicon))
        self.assertEqual(parse("светлый", [choice], lexicon)["patch"], {"tone": "light"})
        same = {"fields": {"tone": {"aliases": {"светлый": "light", "СВЕТЛЫЙ": "dark"}}}}
        self.assertIsNone(parse("Светлый", [choice], same))
        count = {"type": "number", "min": 1, "max": 12}
        fields = [{**count, "id": k} for k in ("pencils", "boxes", "price")]
        vocab = {"fields": {k: {"units": ["шт"]} for k in ("pencils", "boxes", "price")}}
        self.assertIsNone(parse("2 шт", fields, vocab))
        self.assertIsNone(parse("2 шт", fields[-1:], vocab))
        self.assertEqual(parse("2 шт", fields[:1], vocab)["patch"], {"pencils": 2})
        self.assertIsNone(parse("2 шт", fields, {}))
