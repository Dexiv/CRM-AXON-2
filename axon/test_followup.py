"""Synthetic literals, corrections and deliberately missing evidence."""
from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase

from .lab import assistant
from .lab.followup import parse
from .lab.vocabulary import language

ROOT = Path(__file__).resolve().parents[1]


def profile(name):
    if name == "support":
        return json.loads((ROOT / "axon/examples/support.json").read_text("utf-8"))["profile"]
    return json.loads((ROOT / f"architecture/profiles/{name}.json").read_text("utf-8"))


class FollowupTests(TestCase):
    def read(self, name, text, asked=(), facts=None):
        config = profile(name)
        return parse(text, config["fields"], language(config) or None, facts or {}, list(asked))

    def test_only_one_actual_question_and_matching_gender(self):
        for key, answer, value in (("adults", "двое", 2), ("rooms", "два", 2), ("rooms", "2", 2),
                                   ("adults", "одна", 1), ("rooms", "один", 1)):
            with self.subTest(key=key, answer=answer):
                self.assertEqual(self.read("hotel", answer, [key]), {
                    "patch": {key: value}, "spans": {key: [0, len(answer)]}, "dates": None})
        for asked in ([], ["adults", "rooms"], ["rooms", "rooms"], ["unknown"], ["contact"]):
            self.assertIsNone(self.read("hotel", "2", asked))
        for answer in ("двое", "троих", "одна", "одну", "две", "одно", "0", "7"):
            self.assertIsNone(self.read("hotel", answer, ["rooms"]))

    def test_party_total_is_not_a_subgroup(self):
        for text in ("давайте всё-таки троих", "тогда двое", "нас будет трое", "нас 3"):
            for asked in ([], ["adults"], ["rooms"], ["adults", "rooms"]):
                with self.subTest(text=text, asked=asked):
                    self.assertIsNone(self.read("hotel", text, asked, {"rooms": 1}))
        for text, literal, value in (("  Давайте всё-таки троих!", "троих", 3), ("тогда двое", "двое", 2),
                                     (" нас будет трое. ", "трое", 3)):
            result = self.read("sport", text, ["participants"])
            self.assertEqual(result["patch"], {"participants": value})
            left, right = result["spans"]["participants"]
            self.assertEqual(text[left:right], literal)
        self.assertEqual(self.read("sport", "нас будет трое")["patch"], {"participants": 3})
        self.assertIsNone(self.read("sport", "нас будет 9", ["participants"]))

    def test_quantity_correction_checks_previous_fact_and_target(self):
        text = "  Не 2, а 3!"
        result = self.read("support", text, ["devices"], {"devices": 2})
        self.assertEqual(result, {"patch": {"devices": 3}, "spans": {"devices": [10, 11]}, "dates": None})
        for before in ({}, {"devices": 1}, {"devices": 3}, {"problem": "Сеть"}):
            self.assertIsNone(self.read("support", text, ["devices"], before))
        self.assertIsNone(self.read("support", text, [], {"devices": 2}))
        self.assertIsNone(self.read("support", text, ["devices", "problem"], {"devices": 2}))
        self.assertIsNone(self.read("support", "не 2, а 30", ["devices"], {"devices": 2}))
        self.assertIsNone(self.read("hotel", "не два, а трое", ["rooms"], {"rooms": 2}))

    def test_choices_and_profiles_without_a_vocabulary(self):
        for expr in ("не Печать, а Сеть", "Печать на Сеть", "Сеть вместо Печать", "вместо Печать — Сеть"):
            result = self.read("support", expr, facts={"problem": "Печать"})
            self.assertEqual(result["patch"], {"problem": "Сеть"})
            left, right = result["spans"]["problem"]
            self.assertEqual(expr[left:right], "Сеть")
            self.assertIsNone(self.read("support", expr, facts={"problem": "Сеть"}))
            self.assertIsNone(self.read("support", expr))
        self.assertEqual(self.read("support", "тогда 3", ["devices"])["patch"], {"devices": 3})
        self.assertEqual(self.read("support", "Сеть", ["problem"])["patch"], {"problem": "Сеть"})
        self.assertIsNone(self.read("support", "Сеть"))
        self.assertIsNone(self.read("support", "двое", ["devices"]))

    def test_choice_aliases_are_checked_against_pinned_values(self):
        result = self.read("hotel", "Не твин, а дабл", facts={"category": "Twin"})
        self.assertEqual(result["patch"], {"category": "Double"})
        self.assertIsNone(self.read("hotel", "Не твин, а дабл", facts={"category": "Family"}))
        self.assertEqual(self.read("sport", "Всё-таки йогу", ["service"])["patch"], {"service": "yoga"})
        self.assertEqual(self.read("sport", "йога на плавание", facts={"service": "yoga"})["patch"],
                         {"service": "swimming"})
        self.assertIsNone(self.read("sport", "йога на абонемент", facts={"service": "yoga"}))
        fields = profile("support")["fields"]
        duplicate = dict(fields[0], id="branch")
        self.assertIsNone(parse("Печать", [*fields, duplicate], None, {}, ["problem"]))

    def test_no_commands_private_fields_partial_or_questionable_amounts(self):
        for text in ("да", "нет", "false", "позовите менеджера", "2?", "2 или 3", "не 2", "2.5", "-2",
                     "2 + 1", "2\n3", "02", "2 по цене 1", "по 2", "может три", "всего 3 за день",
                     "давайте всё-таки троих если дешевле", "не 2, а 3 и новый адрес", "оплачено"):
            self.assertIsNone(self.read("sport", text, ["participants"], {"participants": 2}), text)
        for key in ("price", "status", "consent", "discount", "role"):
            spec = {"id": key, "title": "Число", "type": "number", "min": 1, "max": 10}
            self.assertIsNone(parse("2", [spec], None, {}, [key]))

    def test_metadata_is_generic_and_read_only(self):
        spec = {"id": "boxes", "title": "Коробки", "type": "number", "min": 1, "max": 9}
        for form, accepted, rejected in (("feminine", "две", "два"), ("neuter", "одно", "одна")):
            vocabulary = {"fields": {"boxes": {"count_form": form}}}
            inputs = [[spec], vocabulary, {}, ["boxes"]]
            before = deepcopy(inputs)
            self.assertIsNotNone(parse(accepted, *inputs))
            self.assertIsNone(parse(rejected, *inputs))
            self.assertEqual(inputs, before)

    def test_fallback_does_not_infer_a_question_from_missing_fields(self):
        for name, key, asked, text, expected in (
                ("hotel", "rooms", ["rooms"], "двое", {}),
                ("hotel", "adults", ["adults"], "нас будет трое", {}),
                ("hotel", "adults", [], "2", {}),
                ("hotel", "adults", ["adults"], "двое", {"adults": 2}),
                ("support", "devices", [], "2", {}),
                ("support", "devices", ["devices"], "2", {"devices": 2}),
                ("sport", "participants", ["participants"], "давайте всё-таки троих", {"participants": 3})):
            config = profile(name)
            with self.subTest(key=key, asked=asked, text=text):
                reply = assistant.interpret(
                    assistant.local_provider, turn_id="test", text=text, fields=config["fields"],
                    facts={}, missing=[key], private=set(), lexicon=language(config) or None, asked=asked)
                self.assertEqual(reply.patch, expected)
