"""A local business name is understood only where its editor enabled it."""
import json
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .lab import phrases
from .models import Audit, Offer
from .test_api import Lab, BASE, HOTEL, post, command
from .test_intake import General
from .test_phrases import proposal


TERM = {"field": "category", "value": "Twin", "phrase": "Лесной домик", "in_message": True}


@override_settings(AXON_FIXTURES=True)
class CompoundNames(Lab, TestCase):
    def test_verified_alias_and_same_text_in_an_old_chat(self):
        question = "Сколько стоит Лесной домик с 10 по 12 февраля на двоих взрослых, один номер, без детей?"
        trial = proposal([TERM]) | {"examples": [question, "Лесной домик или Double", "Хочу Лесной домик со скидкой"]}
        response = post(self.admin, HOTEL, trial)
        self.assertEqual(response.status_code, 200, response.content)
        preview = response.json()
        expected = {"category": "Twin", "adults": 2, "rooms": 1, "children_ages": "none"}
        self.assertEqual(preview["results"], [{"before": None, "after": expected}]
                         + [{"before": None, "after": None}] * 2)
        self.configure(preview["config"])
        self.send(command("message", text=question))
        self.assertNotIn("category", self.guest.get(self.path).json()["fields"])
        self.open()
        with patch.object(openai_provider, "_post") as external:
            event = command("message", text=question)
            self.assertIn("год", self.send(event)["reply"])
            self.assertEqual(self.guest.get(self.path).json()["fields"], expected)
            audit = Audit.objects.get(topic="case.command", payload__event=event["event_id"])
            self.assertEqual(question[slice(*audit.payload["interpretation"]["spans"]["category"])], "Лесной домик")
            self.assertFalse(Offer.objects.exists())
            self.assertEqual(self.send(command("message", text="2027"))["offer"]["total"], "10000.00")
            external.assert_not_called()

    def test_ambiguous_phrases_and_numbers_are_not_grammar(self):
        for phrase in ("шесть", "восемь гостей", "апреля", "номер", "Твин особый", "до", "две комнаты"):
            with self.subTest(phrase=phrase):
                result = post(self.admin, HOTEL, proposal([TERM | {"phrase": phrase}]))
                self.assertEqual(result.status_code, 400, result.content)
        for flag in (None, "yes", 1):
            self.assertEqual(post(self.admin, HOTEL, proposal([TERM | {"in_message": flag}])).status_code, 400)
        self.assertEqual(post(self.admin, HOTEL, proposal([TERM, TERM | {"phrase": "Лесной"}])).status_code, 400)

    def test_sport_service_embedded_in_a_question(self):
        url = BASE + "/profiles/sport"
        term = {"field": "service", "value": "yoga", "phrase": "Утренний баланс", "in_message": True}
        text = "Сколько стоит абонемент на Утренний баланс на двоих?"
        preview = post(self.admin, url, proposal([term]) | {"examples": [text]}).json()
        self.assertEqual(preview["results"][0]["after"], {"service": "yoga", "kind": "membership", "participants": 2})
        post(self.admin, url, {"action": "save", "revision": 2, "config": preview["config"]})
        result = post(self.admin, url, {"action": "test_chat", "revision": 3, "messages": [text]}).json()
        self.assertEqual(result["steps"][0]["calculation"]["total"], "6000.00")

    def test_exact_and_embedded_names_cannot_disagree(self):
        exact = {"field": "category", "value": "Double", "phrase": "Лесной домик пожалуйста"}
        for entries in ([TERM, exact], [exact, TERM]):
            self.assertEqual(post(self.admin, HOTEL, proposal(entries)).status_code, 400)

    def test_actions_are_neither_names_nor_embedded_evidence(self):
        for text in ("Спишите деньги", "Верните деньги", "Charge my card", "Подтвердите", "Есть ли"):
            for flag in (False, True):
                data = proposal([TERM | {"phrase": text, "in_message": flag}])
                self.assertEqual(post(self.admin, HOTEL, data).status_code, 400, text)
        old = [TERM | {"phrase": "Спишите деньги"}]
        self.assertIsNone(phrases.interpret(old, old[0]["phrase"]))


class PortableTerms(General, TestCase):
    def test_support_cannot_change_problem_with_punctuation(self):
        inline = {"phrase": "Принтер", "field": "problem", "value": "Печать", "in_message": True}
        exact = {"phrase": "Принтер пожалуйста", "field": "problem", "value": "Сеть"}
        cfg = json.loads((Path(__file__).parent / "examples/support.json").read_text("utf-8"))
        cfg["phrases"] = [inline, exact]
        self.assertEqual(post(self.admin, self.url, {"action": "save", "revision": 2,
                                                     "config": cfg}).status_code, 400)

    def test_neutral_profile_obeys_opt_in(self):
        cfg = json.loads((Path(__file__).parent / "examples/support.json").read_text("utf-8"))
        cfg["phrases"] = [{"phrase": "Принтер", "field": "problem", "value": "Печать", "in_message": True}]
        self.assertEqual(post(self.admin, self.url, {"action": "save", "revision": 2,
                                                     "config": cfg}).status_code, 200)
        self.publish(3)
        self.open("desk")
        self.assertEqual(self.text("Нужен принтер")["fields"], {"problem": "Печать"})
        self.assertEqual(self.text("2")["missing"], ["model"])
