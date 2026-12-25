"""§§3.2.1, 3.2.3–6. A repeated headcount must not silently choose a duration."""
from datetime import timedelta
import json
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_alternatives53 as scenarios
from .core import openai_provider
from .models import Operation
from .test_alternatives53 import length, option
from .test_api import Lab
from .test_guard35 import read
from .test_model_transport import change


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Duration77(Lab, TestCase):
    before = scenarios.Comparisons.before
    ask = scenarios.Comparisons.ask
    choice_context = scenarios.Comparisons.choice_context
    prepare_action = scenarios.Comparisons.prepare_action

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="offline"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))
        fixture = Path(__file__).resolve().parents[1] / "outputs/pilot/profile51-family.json"
        self.configure(json.loads(fixture.read_bytes()))
        self.open()
        self.offer = self.issue(dict(check_in="2026-12-21", check_out="2026-12-23", adults=2,
                                     rooms=1, children_ages="6", category="Twin"))

    def test_list_replacement_can_be_spoken_but_needs_two_grounded_readings(self):
        text = "А с сыном восьми лет на 3 ночи сколько выйдет?"
        def request(quote, age="8"):
            return option("original", change("children_ages", age, quote), length("на 3 ночи"))
        a, b = request("восьми лет"), request("сыном восьми лет")
        self.assertNotIn("KGS", self.ask(text, a, request("восьми лет", "7")))
        self.assertNotIn("KGS", self.ask(text, request("восьми лет", "7")))
        self.assertIn("20 100 KGS", self.ask(text, a, b))

    def test_paraphrased_evidence_needs_another_complete_read(self):
        text = "А если сына возьмём, ему 8, и останемся на три ночи, сколько доплатим к первому варианту?"
        def request(quote):
            return option("original", change("children_ages", "8", quote), length("на три ночи"))
        a, bad = request("ему 8"), request("8 лет")
        self.assertNotIn("KGS", self.ask(text, a, bad, bad))
        self.assertIn("20 100 KGS", self.ask(text, bad, a, request("ему 8")))

    def test_an_unassigned_number_is_not_a_price(self):
        text = "А если пятеро, с сыном восьми лет на 3 ночи?"
        a = option("original", change("children_ages", "8", "восьми лет"), length("на 3 ночи"))
        self.assertIn("что меняется", self.ask(text, a))
        self.assertNotIn("choice_id", self.last_result)

    def two_terms(self):
        self.assertIn("15 000", self.ask(
            "А если без сына на три ночи?",
            option("original", change("children_ages", "none", "без сына"), length("три ночи"))))
        self.assertIn("20 000", self.ask(
            "А если вдвоём на четыре ночи?", option("v1", length("четыре ночи", 4))))
        return self.prepare_action()

    def test_repeated_group_with_new_term_requires_an_independent_match(self):
        self.assertIn("15 000", self.ask(
            "А если без сына на три ночи?",
            option("original", change("children_ages", "none", "без сына"), length("три ночи"))))
        term = length("на четыре ночи", 4)
        absence = change("children_ages", "none", "без сына")
        full = option("v1", change("adults", "2", "вдвоём"), absence, term)
        short = option("v1", absence, term)
        text = "А если без сына, вдвоём на четыре ночи?"
        for a, b in ((full, short), (short, full), (short, option("v1", term))):
            self.assertNotIn("KGS", self.ask(text, a, b, read("other")))
            self.assertNotIn("choice_id", self.last_result)
            self.assertNotIn("KGS", self.ask(text, a, b, read("same", "original")))
        self.assertIn("20 000", self.ask(text, short, full, read("same", "v1")))
        data = json.loads(json.loads(self.api.call_args_list[-1].args[0])["input"])
        self.assertEqual(set(data), {"text", "options", "order"})
        self.assertNotIn("@N4", str(data))

    def test_changed_component_cannot_pass_as_a_repeat(self):
        self.ask("А если без сына на три ночи?",
                 option("original", change("children_ages", "none", "без сына"), length("три ночи")))
        term = length("на четыре ночи", 4)
        full = option("v1", change("adults", "3", "трое взрослых"), term)
        self.assertNotIn("KGS", self.ask("Если нас трое взрослых на четыре ночи?", full, option("v1", term)))
        self.assertNotIn("choice_id", self.last_result)

    def test_omitted_count_can_only_narrow_the_duration_question(self):
        self.two_terms()
        reply = self.ask("Мы всё-таки вдвоём, во сколько обойдётся?",
                         option("v1"), option("ambiguous", change("adults", "2", "вдвоём")),
                         scenarios.magnitude(2, "вдвоём"))
        self.assertIn("ночей", reply)
        self.assertNotIn("ребёнок", reply)
        self.assertNotIn("KGS", reply)
        self.assertNotIn("choice_id", self.last_result)

    def test_two_equal_groups_need_only_duration_after_a_detour(self):
        old = self.two_terms()
        self.ask("А скидка за длительность будет?", read("price_discount_ru"))
        prompt = self.ask("Мы всё-таки вдвоём, во сколько обойдётся?",
                          option("v2", change("guest_count", "2", "вдвоём")),
                          position=scenarios.magnitude(2, "вдвоём"))
        self.assertNotIn("KGS", prompt)
        self.assertIn("ночей", prompt)
        self.assertNotIn("ребёнок", prompt)
        self.assertNotIn("choice_id", self.last_result)
        self.send(old, 409)
        reply = self.ask("Три ночи", option("answer:v1", length("Три ночи")))
        self.assertTrue(self.choice_context(["v1"])["awaiting_duration"])
        self.assertIn("15 000", reply)
        self.assertNotIn("20 000", reply)
        self.assertFalse(Operation.objects.exists())

    def test_repeated_count_and_simple_yes_do_not_answer_duration(self):
        self.two_terms()
        question = option("ambiguous", change("guest_count", "2", "2 человека"))
        self.assertIn("ночей", self.ask("Тогда 2 человека, сколько стоит?", question))
        repeat = option("v1", change("guest_count", "2", "2 человека"))
        self.assertNotIn("KGS", self.ask("2 человека", repeat))
        self.assertNotIn("KGS", self.ask("Ага", option("answer:v1")))
        self.assertNotIn("choice_id", self.last_result)
        reply = self.ask("Четыре ночи", option("answer:v1", length("Четыре ночи", 4)))
        self.assertIn("20 000", reply)

    def test_position_or_explicit_duration_still_identifies_the_option(self):
        self.two_terms()
        reply = self.ask("The second option for 2 people?",
                         read("compare_en", "v1", [change("guest_count", "2", "2 people")]))
        self.assertIn("15 000", reply)
        self.assertNotIn("?", reply)
        reply = self.ask("Тогда 2 человека на 4 ночи?",
                         option("v2", change("guest_count", "2", "2 человека"), length("4 ночи", 4)))
        self.assertIn("20 000", reply)
        self.assertNotIn("?", reply)

    def test_duration_after_a_long_pause_uses_the_saved_group(self):
        self.two_terms()
        self.now.return_value += timedelta(days=2)
        question = self.ask("How much for 2 of us?",
                            read("compare_en", "v1", [change("guest_count", "2", "2 of us")]))
        self.assertIn("How many nights", question)
        self.assertNotIn("KGS", question)
        reply = self.ask("Four nights", read("compare_en", "answer:v1", [length("Four nights", 4)]))
        self.assertIn("20 000", reply)
        self.assertNotIn("13 400", reply)
        self.assertIn("choice_id", self.last_result)

    def test_answer_to_an_open_choice_still_needs_a_distinct_duration(self):
        self.two_terms()
        self.assertNotIn("KGS", self.ask("Напомните тот вариант?", option("ambiguous")))
        repeat = option("answer:v1", change("guest_count", "2", "2 человека"))
        question = self.ask("Тот, где 2 человека", repeat)
        self.assertNotIn("KGS", question)
        self.assertIn("ночей", question)
        self.assertIn("20 000", self.ask("На 4 ночи", option("answer:v1", length("4 ночи", 4))))
