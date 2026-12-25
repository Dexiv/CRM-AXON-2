"""Synthetic single-attribute checks. No provider calls or CRM writes."""
import json
from unittest import TestCase

from .core import attribute_review, model_transport, reasoning, validation_trace
from .test_integer_lists import sample, proposed
from .test_reasoning import change


TEXT = "Ей шесть. Пока хочу просто понять, сколько выйдет за весь отдых."


def verdict(*changes, intent="estimate_only"):
    return dict(ask="", intent=intent, changes=list(changes))


class AttributeReview(TestCase):
    def read(self, text, primary, second):
        packet = sample(text, asked=["note"])
        with validation_trace.capture(packet) as events:
            result = reasoning.interpret(packet, lambda _: proposed("6", primary),
                                         attribute_reader=lambda _: second)
        return result, events

    def test_independent_positions_and_no_prior_values(self):
        data = sample(TEXT, asked=["note"], facts={"count": 4})
        wire = json.loads(model_transport._request(data, "offline", verification=attribute_review.READ)[0])
        payload = json.loads(wire["input"])
        self.assertEqual(set(payload), {"text", "fields", "guidance", "quote_parts"})
        self.assertEqual(payload["text"], TEXT)
        self.assertEqual(payload["quote_parts"]["#B"], "шесть")
        roles = wire["text"]["format"]["schema"]["properties"]["changes"]["items"]["properties"]
        self.assertEqual(set(roles["evidence"]["enum"]), set(payload["quote_parts"]))

    def test_estimate_survives_different_boundaries_on_the_same_number(self):
        for primary, evidence in (("Ей шесть", "#B"), ("шесть", "#B"),
                                  ("Ей шесть", "Ей шесть."), ("шесть", "Ей шесть")):
            with self.subTest(primary=primary, evidence=evidence):
                result, events = self.read(TEXT, primary, verdict(change("item", 6, evidence)))
                self.assertEqual(result.patch, {"note": "6"})
                self.assertTrue(result.estimate_only)
                self.assertEqual(events[-1]["code"], "attribute_verified")

    def test_separate_count_and_item(self):
        second = verdict(change("count", 1, "#A"), change("item", 6, "#D"), intent="complete")
        result, _ = self.read("Один, ему шесть лет", "шесть лет", second)
        self.assertEqual(result.patch, {"note": "6"})
        self.assertFalse(result.estimate_only)

    def test_rejections_are_distinct_and_never_echo_input(self):
        for text, second, code in (
            (TEXT, {}, "attribute_format"),
            (TEXT, verdict(change("item", 6, "#Z")), "attribute_span"),
            (TEXT, verdict(change("item", 6, "#A")), "attribute_span"),
            (TEXT, verdict(change("item", 7, "#B")), "attribute_value"),
            (TEXT, verdict(change("item", True, "#B")), "attribute_value"),
            (TEXT, verdict(), "attribute_role"),
            ("Их шесть", verdict(intent="count_only"), "attribute_role"),
            ("Ей не шесть", verdict(intent="uncertain"), "attribute_uncertain"),
            ("Ей шесть или семь", verdict(change("item", 6, "#B")), "attribute_extra_quantity"),
        ):
            with self.subTest(code=code):
                result, events = self.read(text, "шесть", second)
                self.assertFalse(result.patch)
                self.assertEqual(result.ask, "note")
                self.assertEqual(events[-1], dict(phase="verification", code=code, fields=["note"]))
                self.assertNotIn("шесть", str(events))
