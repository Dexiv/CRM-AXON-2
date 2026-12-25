"""Offline end-to-end checks of quote repair through the real provider envelope."""
from copy import deepcopy
from functools import partial
import json
import os
from unittest import TestCase
from unittest.mock import patch

from .core import model_transport, openai_provider, reasoning, validation_trace
from .test_model_transport import answer, change, packet, response


def hotel():
    return packet(text="привет, нужен один номер на двоих взрослых",
                  fields=[dict(id=key, title=title, type="number", min=1, max=12)
                          for key, title in (("rooms", "Номера"), ("adults", "Взрослые"))],
                  missing=["rooms", "adults"], asked=[], field_guidance={})


def stay(rooms="один номер", adults="двоих взрослых"):
    return answer(changes=[change("rooms", "1", rooms), change("adults", "2", adults)])


def color(span, value="Белый"):
    return answer(changes=[change("color", value, span)])


class QuoteRepairTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AXON_OPENAI_API_KEY="synthetic",
                                     AXON_OPENAI_MODEL="test-model", clear=True))
        self.post = self.enterContext(patch.object(openai_provider, "_post"))
        self.bad = color("absent-source")

    def turn(self, data, *readings):
        before = deepcopy(data)
        self.post.reset_mock()
        self.post.side_effect = [response(x) if isinstance(x, dict) else x for x in readings]
        with validation_trace.capture(data) as events:
            result = reasoning.interpret(data, model_transport.propose, priced=True,
                                         verify=partial(model_transport.review, complete=True))
        self.assertEqual(data, before)
        self.assertLessEqual(self.post.call_count, 3)
        self.assertEqual(self.post.call_count, len(readings))
        self.checks = [e["code"] for e in events]
        self.requests = [json.loads(c.args[0]) for c in self.post.call_args_list]
        self.inputs = [json.loads(req["input"]) for req in self.requests]
        return result

    def reject(self, data, *readings):
        result = self.turn(data, *readings)
        self.assertEqual((result.intent, result.patch), ("handoff", {}))

    def test_primary_repair_then_independent_reading_preserve_both_spans(self):
        data = hotel()
        result = self.turn(data, stay("одного номера"), stay("#D:E", "#G:H"), stay())
        self.assertEqual(result.patch, {"rooms": 1, "adults": 2})
        self.assertEqual({k: data["text"][a:b] for k, (a, b) in result.spans.items()},
                         {"rooms": "один номер", "adults": "двоих взрослых"})
        self.assertEqual(self.checks, ["evidence_not_found", "verified"])
        self.assertNotIn("quote_parts", self.inputs[0])
        self.assertEqual(self.inputs[1]["quote_parts"],
                         dict(zip("ABCDEFGH", "привет , нужен один номер на двоих взрослых".split())))
        self.assertNotIn("одного номера", str(self.requests[1:]))
        self.assertNotIn("changes", self.inputs[2])
        self.assertNotIn("error", self.inputs[2])

    def test_verifier_can_repair_without_seeing_first_reading(self):
        result = self.turn(hotel(), stay(), stay(adults="absent-source"), stay("#D:E", "#G:H"))
        self.assertEqual(result.patch, {"rooms": 1, "adults": 2})
        self.assertEqual(self.checks, ["evidence_not_found", "verified"])
        self.assertNotIn("quote_parts", self.inputs[1])
        self.assertIn("quote_parts", self.inputs[2])
        self.assertNotIn("absent-source", str(self.requests[2]))
        self.assertEqual(self.inputs[1], {k: v for k, v in self.inputs[2].items() if k != "quote_parts"})

    def test_other_profile_exact_inclusive_range_with_punctuation_and_spacing(self):
        text = "Белые,  пожалуйста! Розы"
        data = packet(text=text, facts={"size": "M"}, missing=["kind", "color"],
                      clarification={"asked": "color", "text": "Какого цвета розы?"})
        result = self.turn(data, self.bad, color("#A:C"), color("#A:A"))
        self.assertEqual(result.patch, {"color": "Белый"})
        self.assertEqual(result.spans, {"color": (0, len("Белые,  пожалуйста"))})
        for item in self.inputs[1:]:
            self.assertEqual(item["quote_parts"], dict(A="Белые", B=",", C="пожалуйста", D="!", E="Розы"))
            for key in ("asked", "facts", "clarification", "text"):
                self.assertEqual(item[key], data[key])

    def test_invalid_ranges_fail_closed_without_another_attempt(self):
        for ref in ("#A", "#A:", "#:A", "#a:b", "#B:A", "#A:Z", "#AA:C", "#A:B ",
                    "#A:A#B:B", "#А:А", "#A:A\n", "#A::C"):
            with self.subTest(ref=ref):
                self.reject(packet(), self.bad, color(ref))
                self.assertIn("proposal_rejected", self.checks)

    def test_punctuation_alone_is_not_evidence_even_on_verifier_retry(self):
        data = packet(text="Белые розы,?!")
        for ref in ("#C:C", "#C:E"):
            with self.subTest(ref=ref):
                self.reject(data, self.bad, color(ref))
                self.assertIn("proposal_rejected", self.checks)
                self.reject(data, answer(), self.bad, color(ref))
                self.assertIn("proposal_rejected", self.checks)

    def test_no_relabeling_field_or_value_and_no_change_of_scope(self):
        for altered in (color("#A:A", "Красный"), color("#A:A", "#A:A"),
                        answer(changes=[change("#A:A", "Белый", "#A:A")]),
                        answer(changes=[change("kind", "Розы", "#B:B")]),
                        answer(changes=[change("color", "Белый", "#A:A"), change("kind", "Розы", "#B:B")]),
                        answer("clarify", [], "#A:A")):
            with self.subTest(altered=altered):
                self.reject(packet(), self.bad, altered)
        self.reject(hotel(), stay("absent-source"), answer(changes=[change("rooms", "1", "#C:H")]))
        self.assertIn("repair_conflict", self.checks)

    def test_repair_still_checks_overlap_and_verifier_field_coverage(self):
        self.reject(hotel(), stay("absent-source"), stay("#D:G", "#G:H"))
        self.assertIn("overlap", self.checks)
        self.reject(hotel(), stay("absent-source"), stay("#D:E", "#G:H"),
                    answer(changes=[change("rooms", "1", "#C:H")]))
        self.assertIn("field_set_mismatch", self.checks)

    def test_index_is_not_authority_to_pick_a_repeated_excerpt(self):
        data = packet(text="Белые розы, Белые тюльпаны")
        for ref in ("#A:A", "#D:D"):
            with self.subTest(ref=ref):
                self.reject(data, self.bad, color(ref))
                self.assertIn("ambiguous_evidence", self.checks)
        self.reject(data, self.bad, color("#A:B"), color("#D:E"))
        self.assertIn("evidence_mismatch", self.checks)

    def test_competing_option_and_irrelevant_evidence_cannot_override_literals(self):
        data = packet(text="Красный или Белый?")
        self.reject(data, self.bad, color("#A:A"))
        self.assertIn("option_conflict", self.checks)
        self.reject(data, self.bad, color("#C:C"), color("#A:A", "Красный"))
        self.assertIn("value_mismatch", self.checks)
        self.reject(packet(), self.bad, color("#B:B"), color("Белые"))
        self.assertIn("evidence_mismatch", self.checks)

    def test_clipped_quantity_still_needs_the_complete_clause(self):
        data = hotel() | {"text": "Привет! Нас будет двое взрослых."}
        bad = answer(changes=[change("adults", "2", "absent-source")])
        self.reject(data, bad, answer(changes=[change("adults", "2", "#E:F")]))
        self.assertIn("incomplete_quantity_clause", self.checks)

    def test_budget_is_shared_between_primary_repair_and_verification(self):
        for replies in ((self.bad, self.bad), (self.bad, color("#A:A"), self.bad),
                        (answer(), self.bad, color("#Z:Z")), (self.bad, TimeoutError()),
                        (answer(), self.bad, TimeoutError())):
            with self.subTest(replies=replies):
                self.reject(packet(), *replies)

    def test_literal_fallback_when_labels_are_unsafe_or_oversize(self):
        for text in ("Белые #розы", "Белые" + " да" * 26, "Белые " + "я" * 507):
            with self.subTest(text=text[:20]):
                self.reject(packet(text=text), self.bad, color("#A:A"))
                self.assertNotIn("quote_parts", self.inputs[1])
                self.assertEqual(self.turn(packet(text=text), self.bad, answer(), answer()).patch,
                                 {"color": "Белый"})

    def test_metadata_budget_can_disable_labels_but_not_literal_repair(self):
        # Measure the normal repair envelope, then leave no spare room for a map.
        data = packet(error="evidence_not_found", instructions="")
        initial, _ = model_transport._request(data, "test-model")
        data["instructions"] = "x" * (openai_provider._MAX_REQUEST - len(initial) + 1)
        self.post.return_value = response(answer())
        self.assertEqual(model_transport.propose(data), answer())
        body = self.post.call_args.args[0]
        self.assertLessEqual(len(body), openai_provider._MAX_REQUEST)
        self.assertNotIn("quote_parts", json.loads(json.loads(body)["input"]))
        self.post.return_value = response(color("#A:A"))
        with self.assertRaises(ValueError):
            model_transport.propose(data)

    def test_unrequested_range_is_not_expanded_on_a_normal_reading(self):
        result = self.turn(packet(), color("#A:A"), color("#A:A"), answer())
        self.assertEqual(result.patch, {"color": "Белый"})
        self.assertEqual(self.checks, ["evidence_not_found", "verified"])
        self.assertNotIn("quote_parts", self.inputs[0])
