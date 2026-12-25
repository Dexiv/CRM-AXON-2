"""Read-only preview references. These tests never call a provider."""
from copy import deepcopy
from functools import partial
import json
from unittest import TestCase
from unittest.mock import patch

from .core import model_transport, preview_evidence, price_dialogue, reasoning, relative, validation_trace
from .extensions.periods import _party_reference
from .test_preview52 import candidate, draft
from .test_reasoning import change


def compare(packet, phrase, *entries):
    response = dict(intent="preview", changes=[change("duration", 3, phrase), *entries], ask="")
    return relative.comparison(packet, candidate(phrase), lambda p: relative.preview_result(p, response))


class QuantityPreviewTests(TestCase):
    def test_same_total_does_not_hide_different_occupants_in_the_price(self):
        from .extensions.sales_flow import _stay_scope
        family = _stay_scope(dict(rooms=1, adults=2, children_ages="6"))
        adults = _stay_scope(dict(rooms=1, adults=3, children_ages="none"))
        self.assertIn("взрослых — 2, один ребёнок (6 лет)", family)
        self.assertIn("взрослых — 3, без детей", adults)
        self.assertIn("6, 11", _stay_scope(dict(rooms=1, adults=1, children_ages="6,11")))

    def test_reference_never_becomes_a_write_or_a_model_fact(self):
        for citation, phrase in (("нас трое", "3 ночи"), ("нас 3", "3 ночи"),
                                 ("с нас троих", "три ночи"), ("same three people", "three days")):
            packet = draft(f"{citation}, {phrase}?")
            packet["preview_counts"] = {"count": 3}
            before = deepcopy(packet)
            for review in (False, "preview", "consult"):
                wire = json.loads(model_transport._request(packet, "offline", verification=review)[0])
                data = json.loads(wire["input"])
                self.assertNotIn("preview_counts", data)
                self.assertNotIn("count", data["facts"])
                if review == "preview":
                    self.assertIn("same:count", str(wire["text"]))
            result = compare(packet, phrase, change("same:count", 3, citation))
            self.assertEqual(result.preview_end, "2027-01-08")
            self.assertFalse(result.patch)
            self.assertEqual(packet, before)

    def test_rejects_conflicts_overlaps_cropped_numbers_and_unaccounted_values(self):
        for text, excerpt, value in (
                ("нас 4", "нас 4", 4), ("нас 4", "нас 4", 3), ("нас 13", "нас 1", 3),
                ("нас четверо", "нас четверо", 4), ("нас 3-4", "нас 3", 3),
                ("нас 3.5", "нас 3", 3), ("нас 3%", "нас 3", 3), ("нас #3", "нас #3", 3),
                ("нас +3", "нас +3", 3), ("нас 3 или 5", "нас 3", 3),
                ("нас 3 или пять", "нас 3", 3), ("нас 3", "3 ночи", 3),
                ("нас 3, нас 3", "нас 3", 3), ("нас 3", "нас", 3)):
            with self.subTest(text=text, excerpt=excerpt):
                packet = draft(text + ", 3 ночи?")
                packet["facts"]["count"] = 3
                with validation_trace.capture(packet) as events:
                    result = compare(packet, "3 ночи", change("same:count", value, excerpt))
                self.assertFalse(result.patch or result.preview_end)
                self.assertTrue(events)
                self.assertNotIn(text, str(events))

    def test_prior_duration_and_count_must_each_be_supported(self):
        packet = draft("нас 3, а за 3 ночи вместо двух?")
        packet["facts"]["count"] = 3
        count = change("same:count", 3, "нас 3")
        previous = change("previous", 2, "двух")
        self.assertTrue(compare(packet, "3 ночи", count, previous).preview_end)
        for entries in ((count,), (previous,), (count, count), (dict(count, value=True), previous)):
            result = compare(packet, "3 ночи", *entries)
            self.assertFalse(result.patch or result.preview_end)

    def test_old_value_can_be_in_one_broader_quote_only(self):
        full, short = "за три ночи вместо двух", "три ночи"
        packet = draft(full)
        def review(first, second, previous=2):
            response = dict(intent="preview", ask="", changes=[
                change("duration", 3, second), change("previous", previous, "двух")])
            return relative.comparison(packet, candidate(first), lambda p: relative.preview_result(p, response))
        self.assertTrue(review(full, short).preview_end)
        self.assertTrue(review(short, full).preview_end)
        for result in (review(full, full), review(full, "ночи"), review(short, full, 1),
                       review(full, "двух"), review("три дня", full)):
            self.assertFalse(result.preview_end or result.patch)

    def test_single_attribute_is_not_a_partial_list(self):
        packet = draft("value 6, three days")
        packet["fields"][-1]["integer_list"] = dict(min=0, max=17, max_items=5)
        for value, expected in (("6", True), ("6,8", False), ("none", False), ("18", False)):
            packet["facts"]["note"] = value
            result = compare(packet, "three days", change("same:note", 6, "value 6"))
            self.assertEqual(bool(result.preview_end), expected)

    def test_party_projection_needs_complete_public_components(self):
        fields = [dict(id="adults", type="number", min=1, max=12),
                  dict(id="children_ages", type="text", max_length=23),
                  dict(id="guest_count", type="number", min=1, max=20)]
        for ages, expected in (("6", 3), ("6,7", 4), ("none", 2), ("invalid", None), (None, None)):
            packet = dict(fields=fields, facts={"adults": 2})
            if ages is not None:
                packet["facts"]["children_ages"] = ages
            _party_reference(packet)
            self.assertEqual(preview_evidence.targets(packet).get("same:guest_count"), expected)
            self.assertNotIn("guest_count", packet["facts"])
        fields[1]["private"] = True
        packet = dict(fields=fields, facts={"adults": 2, "children_ages": "6"})
        _party_reference(packet)
        self.assertNotIn("preview_counts", packet)

    def test_variant_disagreement_preserves_language_and_never_commits(self):
        packet = draft("three days")
        query = candidate("three days")
        for language in ("en", "ky", "ru"):
            other = dict(intent="price_variant_" + language, changes=[], ask="")
            with patch.object(model_transport, "_invoke", return_value=other):
                result = reasoning.interpret(packet, lambda _: dict(query, intent="update"), priced=True,
                    verify=partial(model_transport.review, complete=True, check_coverage=True))
            for decision in (result, relative.comparison(packet, query, lambda _: other)):
                self.assertEqual(decision.price_reply, ("unclear", language))
                self.assertFalse(decision.patch or decision.preview_end)

    def test_different_variant_never_authorizes_pricing_or_mutation(self):
        packet = draft("another configuration?")
        answer = dict(intent="price_variant_en", changes=[], ask="")
        for vote in (answer, dict(answer, intent="update"), dict(answer, intent="handoff")):
            result = price_dialogue.read(packet, answer, lambda _: vote)
            self.assertFalse(result.patch or result.preview_end)
            if vote == answer:
                self.assertEqual(result.price_reply, ("variant", "en"))
            elif vote["intent"] == "handoff":
                self.assertEqual(result.intent, "handoff")
            else:
                self.assertEqual(result.price_reply, ("unclear", "en"))

