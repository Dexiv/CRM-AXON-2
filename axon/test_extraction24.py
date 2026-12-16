"""3.2.1–3.2.3. Offline contracts for voluntary facts. Model decisions are scripted."""
from datetime import date
from functools import partial
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from architecture.profiles.validator import load_profile
from .core import model_transport as transport, reasoning
from .test_model_transport import answer, change
from .test_reasoning import request


def profile_packet(name, text, facts, asked, missing):
    root = Path(__file__).resolve().parents[1]
    profile = load_profile(root / f"architecture/profiles/{name}.json")
    guidance = json.loads((root / f"axon/examples/{name}.assistant.json").read_text(encoding="utf-8"))
    context = dict(fields=profile["fields"], private={"contact"}, facts=facts,
                   asked=[asked], missing=missing)
    return reasoning.packet(text, context, guidance, date(2026, 12, 16), {})


class VoluntaryFacts(TestCase):
    def read(self, packet, *answers):
        # Exercise both envelopes and validators without configuring a model or reading credentials.
        sent = []

        def offline(data, *, verification=False):
            body, ids = transport._request(data, "offline", verification=verification)
            sent.append(json.loads(body))
            return transport._proposal(answers[len(sent) - 1], data, ids)

        with patch.object(transport, "_invoke", side_effect=offline):
            result = reasoning.interpret(packet, transport.propose, priced=True,
                                         verify=partial(transport.review, complete=True),
                                         verify_supplement=partial(transport.review, check_supplement=True))
        self.assertEqual(len(sent), len(answers))
        return result, sent

    def test_verifier_can_repair_a_clipped_quantity_but_not_change_its_value(self):
        text = "New plan, make it four items."
        full = answer(changes=[change("count", "4", "make it four items")])
        short = answer(changes=[change("count", "4", "four items")])
        conflict = answer(changes=[change("count", "3", "four items")])
        data = request(text, asked=["count"])
        accepted, sent = self.read(data, full, short, full)
        self.assertEqual(accepted.patch, {"count":4})
        self.assertIn("quantity_clauses", json.loads(sent[2]["input"]))
        self.assertNotIn("changes", json.loads(sent[2]["input"]))
        for readings in ((full, conflict), (full, short, short), (full, short, conflict)):
            refused, _ = self.read(data, *readings)
            self.assertEqual((refused.intent,refused.patch), ("handoff",{}))

    def test_clipped_quantity_must_be_supported_by_the_same_fragment(self):
        for text, full, other in (
            ("There are 3 adults, plus 3 children.", "There are 3 adults", "3 children"),
            ("There are 3 participants, not 4 participants.", "There are 3 participants", "4 participants"),
            ("There are 3 participants.", "There are 3 participants", "participants"),
        ):
            with self.subTest(text=text):
                first = answer(changes=[change("count", "3", full)])
                second = answer(changes=[change("count", "3", other)])
                refused, _ = self.read(request(text, asked=["count"]), first, second)
                self.assertEqual((refused.intent, refused.patch), ("handoff", {}))

    def test_hotel_23_d_unasked_list_absence_with_no_digits(self):
        data = profile_packet("hotel", "И ещё, балдар болбойт.", {"rooms": 3, "category": "Twin"},
                              "check_in", ["check_in", "check_out", "adults", "children_ages"])
        addition = answer("supplement", [change("children_ages", "none", "балдар болбойт")])
        result, sent = self.read(data, addition, addition)
        self.assertEqual(result.patch, {"children_ages": "none"})
        self.assertTrue(result.verified_supplement)
        self.assertEqual(data["facts"], {"rooms": 3, "category": "Twin"})
        for wire in sent:
            prompt, packet = wire["instructions"], json.loads(wire["input"])
            self.assertIn("explicit absence of all members", prompt)
            self.assertIn("refusing a change", prompt)
            self.assertNotIn("балдар", prompt)
            self.assertNotIn("children_ages", prompt)
            self.assertEqual(packet["asked"], ["check_in"])
            self.assertEqual(packet["text"], data["text"])
            self.assertNotIn("changes", packet)
            self.assertNotIn("evidence", packet)
            self.assertEqual(next(f for f in packet["fields"] if f["id"] == "children_ages")["codes"], ["none"])
        self.assertNotIn("missing", json.loads(sent[1]["input"]))

    def test_sport_voluntary_choice_without_list_rules(self):
        data = profile_packet("sport", "Ещё, разовое посещение.", {"service": "yoga"},
                              "participants", ["participants", "kind"])
        addition = answer("supplement", [change("kind", "class", "разовое посещение")])
        result, sent = self.read(data, addition, addition)
        self.assertEqual(result.patch, {"kind": "class"})
        self.assertTrue(result.verified_supplement)
        for wire in sent:
            self.assertIn(transport._SUPPLEMENT, wire["instructions"])
            self.assertNotIn(transport._LISTS, wire["instructions"])

    def test_false_and_answer_can_coexist(self):
        data = request("Синий, no wrapping.", asked=["color"])
        items = [change("color", "Синий", "Синий"), change("wrap", "false", "no wrapping")]
        result, _ = self.read(data, answer(changes=items), answer(changes=items[::-1]))
        self.assertEqual(result.patch, {"color": "Синий", "wrap": False})
        self.assertFalse(result.verified_supplement)

    def test_review_cannot_drop_the_negative_detail(self):
        data = request("Синий, без упаковки.", asked=["color"])
        color = change("color", "Синий", "Синий")
        first = answer(changes=[color, change("wrap", "false", "без упаковки")])
        result, _ = self.read(data, first, answer(changes=[color]))
        self.assertEqual((result.intent, result.patch), ("handoff", {}))

    def test_unresolved_statements_do_not_trigger_an_extra_read(self):
        for text, intent in [("Упаковку не меняйте.", "clarify"), ("Не знаю, нужна ли упаковка.", "clarify"),
                             ("Без упаковки, если это дешевле.", "clarify"), ("Подождите минуту.", "pause")]:
            with self.subTest(text=text):
                data = request(text, facts={"wrap": True}, asked=["color"])
                result, _ = self.read(data, answer(intent, []))
                self.assertEqual((result.patch, data["facts"]), ({}, {"wrap": True}))
                self.assertEqual(result.reason, "pause" if intent == "pause" else "model_clarification")
