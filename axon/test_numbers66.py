"""§3.2.1–6. Synthetic model contracts, independent of a business template."""
import json
from pathlib import Path
from unittest.mock import Mock

from django.test import SimpleTestCase, TestCase, override_settings

from .core import model_transport, paired_numbers, reasoning, validation_trace
from .models import Conversation, Offer, Operation
from .test_api import command
from .test_intake64 import PreviewLab
from .test_integer_lists import sample
from .test_model_transport import change, answer, response


def packet(text):
    p = sample(text, asked=["note"])
    p.update(quote_intake=True, missing=["note", "count"])
    return p


def pair(item="six", quantity="one unit", raw="6", n="1"):
    return answer(changes=[change("note", raw, item), change("count", n, quantity)])


def vote(item="#B", number="#D", raw=6, n=1, intent="complete"):
    return answer(intent, [change("note", raw, item), change("count", n, number)])


class NumberProof(SimpleTestCase):
    def interpret(self, text, primary, second, expected=1):
        p = packet(text)
        reader = Mock(return_value=second)
        with validation_trace.capture(p) as trace:
            result = reasoning.interpret(p, lambda _: primary, pair_reader=reader)
        self.assertEqual(reader.call_count, expected)
        self.assertNotIn(text, str(trace))
        return result

    def test_new_pair_in_any_order_and_language(self):
        for text, first, second in (
                ("Size six, one unit", pair(), vote()),
                ("One unit, size six", pair("six", "One unit"), vote("#E", "#A")),
                ("Размер алты, one unit", pair("алты"), vote()),
                ("Размер шесть, 1 шт.", pair("шесть", "1 шт"), vote()),
                ("Өлчөмү алты, бир даана", pair("алты", "бир даана"), vote())):
            with self.subTest(text=text):
                result = self.interpret(text, first, second)
                self.assertEqual(result.patch, {"note": "6", "count": 1})
                self.assertEqual(result.attempts, 2)

    def test_two_equal_numbers_require_different_positions(self):
        text = "Размер один, нужен один экземпляр"
        first = pair("Размер один", "один экземпляр", "1")
        result = self.interpret(text, first, vote("#B", "#E", 1))
        self.assertEqual(result.patch, {"note": "1", "count": 1})
        self.assertFalse(self.interpret(text, first, vote("#B", "#B", 1)).patch)

    def test_never_accept_conflicting_or_unverified_data(self):
        for second in (None, {}, vote("#D", "#B"), vote(raw=5), vote(n=True), vote(n=2),
                       vote(item="#Z"), answer("uncertain", []),
                       answer("complete", [change("note", 6, "#B")]*2),
                       answer("complete", [change("note", 6, "#B"), change("other", 1, "#D")])):
            with self.subTest(second=second):
                result = self.interpret("Size six, one unit", pair(), second)
                self.assertFalse(result.patch)
                self.assertEqual(result.intent, "clarify")

    def test_vetoes_and_timeout_do_not_allow_a_write(self):
        for second in (answer("staff", []),):
            result = self.interpret("Size six, one unit", pair(), second)
            self.assertEqual(result.reason, "model_handoff")
        r = paired_numbers.review(packet("Size six, one unit"), pair(), Mock(side_effect=TimeoutError))
        self.assertEqual(r.intent, "handoff")
        self.assertFalse(r.patch)

    def test_refuse_wrong_role_or_omitted_number_before_spending(self):
        for text, first in (
            ("Size six or seven, one unit", pair()),
            ("Size six, one unit for 2", pair()),
            ("Size six, №1", pair(quantity="№1")),
            ("Size six, item @1", pair(quantity="item @1")),
            ("Размер шесть, 1-й номер", pair("шесть", "1-й номер")),
            ("Size six%, one unit", pair()),
            ("Size six, one", pair(quantity="one")),
            ("Not empty but six, one unit", pair("Not empty but six")),
            ("Size six, one unit", pair(raw="7")),
            ("Size six, one unit", pair(n="2")),
            ("Size six, one unit", pair("Size six, one", "one unit")),
            ("Size six, 1.5 units", pair(quantity="1")),
            ("Size six, 1/2 units", pair(quantity="1")),
            ("six, one", pair(quantity="one")),
            ("Size six–one", pair(quantity="one")),
            ("Size six, ten units", pair(quantity="ten units", n="10"))):
            with self.subTest(text=text):
                result = self.interpret(text, first, vote(), expected=0)
                self.assertFalse(result.patch)
                self.assertEqual(result.ask, "note")

    def test_partial_requires_explicit_independent_confirmation(self):
        for key, value, pos, other in (("note", 6, "#B", "count"), ("count", 1, "#D", "note")):
            result = self.interpret("Size six, one unit", pair(),
                                    answer("partial", [change(key, value, pos)]))
            self.assertEqual(result.patch, {key: str(value) if key == "note" else value})
            self.assertEqual(result.reason, "disputed_field")
            self.assertEqual(result.ask, other)

    def test_unsettled_second_quantity_cannot_erase_the_first(self):
        primary = answer(changes=[change("note", "6", "Ему шесть")])
        text = "Ему шесть. Один номер мы пока не решили, может, понадобится больше."
        second = answer("partial", [change("note", 6, "#B")])
        result = self.interpret(text, primary, second)
        self.assertEqual(result.patch, {"note": "6"})
        self.assertEqual(result.ask, "count")
        self.assertFalse(self.interpret(text, primary, vote()).patch)
        self.assertFalse(self.interpret(text, primary, answer("uncertain", [])).patch)

    def test_isolated_member_count_is_left_to_attribute_review(self):
        p = packet("Один, ему шесть лет")
        first = answer(changes=[change("note", "6", "ему шесть лет")])
        self.assertIsNone(paired_numbers.review(p, first, self.fail))
        p = packet("Один участник которому шесть лет")
        first = answer(changes=[change("note", "6", "шесть лет")])
        self.assertIsNone(paired_numbers.review(p, first, self.fail))

    def test_negated_and_conditional_answers_can_be_vetoed(self):
        for text in ("Not size six, one unit", "If size six, one unit"):
            self.assertFalse(self.interpret(text, pair(), answer("uncertain", [])).patch)

    def test_cropped_modifier_is_visible_in_the_independent_claim(self):
        text = "Size six, not one unit"
        self.assertEqual(paired_numbers._statements(text)["#E"]["statement"], "not one unit")
        self.assertFalse(self.interpret(text, pair(), answer("uncertain", [])).patch)

    def test_short_primary_citation_does_not_erase_qualifiers(self):
        text = "Ей шесть, номер нам один на всех."
        self.assertEqual(paired_numbers._statements(text)["#F"]["statement"], "номер нам один на всех")
        result = self.interpret(text, pair("шесть", "номер нам один"), vote("#B", "#F"))
        self.assertEqual(result.patch, {"note": "6", "count": 1})

    def test_no_edits_offers_or_private_fields(self):
        for extra in (dict(facts={"count": 2}), dict(facts={"note": "7"}), dict(missing=["note"]),
                      dict(asked=[]), dict(origin="x"), dict(draft_quote=True), dict(quote_intake=False),
                      dict(clarification={"asked": "note"}), dict(error="retry")):
            p = packet("Size six, one unit") | extra
            self.assertIsNone(paired_numbers.review(p, pair(), self.fail))
        p = packet("Size six, one unit")
        next(s for s in p["fields"] if s["id"] == "count")["private"] = True
        self.assertIsNone(paired_numbers.review(p, pair(), self.fail))

    def test_blind_reader_has_no_prior_claims_or_history(self):
        p = packet("Size six, one unit")
        p.update(facts={"color": "Белый"}, instructions="internal", field_guidance={"color": "internal"})
        wire = json.loads(model_transport._request(p, "offline", verification=paired_numbers.READ)[0])
        payload = json.loads(wire["input"])
        self.assertEqual(set(payload), {"text", "quote_parts", "asked", "fields", "guidance"})
        self.assertNotIn("internal", wire["input"])
        self.assertEqual({f["id"] for f in payload["fields"]}, {"count", "note"})
        self.assertEqual(payload["quote_parts"]["#B"], {"token":"six", "statement":"Size six"})
        self.assertEqual(payload["quote_parts"]["#D"], {"token":"one", "statement":"one unit"})


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class HotelNumbers(PreviewLab, TestCase):
    def setUp(self):
        super().setUp()
        self.configure(json.loads((Path(__file__).resolve().parents[1] /
                                   "outputs/pilot/profile51-family.json").read_bytes()))
        self.open()
        self.chat = Conversation.objects.get(pk=self.path.split("/")[-1])
        self.ask("Сколько выйдет Twin с 21.12.2026 по 23.12.2026 на 2 взрослых?", "ru:price",
                 [change("adults", "2", "2 взрослых"), change("category", "Twin", "Twin"),
                  change("check_in", "2026-12-21", "21.12.2026"),
                  change("check_out", "2026-12-23", "23.12.2026")])
        self.initial = self.chat.case.fields
        self.assertEqual(self.chat.case.focus["question"]["key"], "children_ages")

    def combined(self, review):
        first = answer(changes=[change("children_ages", "6", "Ей шесть"),
                                change("rooms", "1", "номер нам один на всех")])
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(first, voice="ru")), response(review)]
        event = command("message", text="Ей шесть, номер нам один на всех.")
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.api.call_count, 2, result)
        self.assertEqual(result["mode"], "auto", result)
        payload = json.loads(json.loads(self.api.call_args_list[1].args[0])["input"])
        self.assertNotIn("facts", payload)
        self.assertNotIn("Twin", json.dumps(payload))
        self.assertFalse(Operation.objects.exists())
        self.chat.refresh_from_db()
        return result

    def test_065_regression_exact_price_without_consent(self):
        result = self.combined(answer("complete", [change("children_ages", 6, "#B"), change("rooms", 1, "#F")]))
        self.assertEqual(self.chat.case.fields, self.initial | {"children_ages": "6", "rooms": 1})
        self.assertIn("13 400 KGS", result["reply"])
        self.assertTrue(result["reply"].endswith("Это предварительный расчёт."))
        self.assertEqual(Offer.objects.count(), 1)

    def test_partial_confirmation_keeps_only_verified_quantity(self):
        self.combined(answer("partial", [change("rooms", 1, "#F")]))
        self.assertFalse(Offer.objects.exists())
        self.assertEqual(self.chat.case.fields, self.initial | {"rooms": 1})
        self.assertEqual(self.chat.case.focus["question"]["key"], "children_ages")
        self.assertTrue(self.chat.case.focus["question"]["price_inquiry"])

    def test_partial_attribute_then_quantity_preserve_estimate(self):
        self.combined(answer("partial", [change("children_ages", 6, "#B")]))
        self.assertFalse(Offer.objects.exists())
        self.assertEqual(self.chat.case.fields, self.initial | {"children_ages": "6"})
        self.assertEqual(self.chat.case.focus["question"]["key"], "rooms")
        reply = self.ask("1", "keep", [change("rooms", "1", "1")], calls=1)
        self.assertIn("13 400 KGS", reply)
        self.assertTrue(reply.endswith("Это предварительный расчёт."))

    def test_dispute_no_price_no_change(self):
        self.combined(answer("uncertain", []))
        self.assertEqual(self.chat.case.fields, self.initial)
        self.assertTrue(self.chat.case.focus["question"]["price_inquiry"])
        self.assertFalse(Offer.objects.exists())

    def test_known_age_without_a_definite_room_count(self):
        first = answer(changes=[change("children_ages", "6", "Ему шесть")])
        review = answer("partial", [change("children_ages", 6, "#B")])
        self.api.side_effect = [response(dict(first, voice="ru")), response(review)]
        result = self.send(command("message", text="Ему шесть. Один номер мы пока не решили, может, понадобится больше."))
        self.assertEqual(result["mode"], "auto", result)
        self.assertEqual(result["reply"], "Сколько номеров вам нужно?")
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields, self.initial | {"children_ages": "6"})
        self.assertEqual(self.chat.case.focus["question"]["key"], "rooms")
        self.assertTrue(self.chat.case.focus["question"]["price_inquiry"])
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())
