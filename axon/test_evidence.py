"""Contradictory outputs must fail even if the second reading repeats them."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from .core import openai_provider, reasoning
from .test_reasoning import change, request, update
from .test_model_transport import response, answer


class ExplicitEvidenceTests(TestCase):
    def test_exact_option_or_literal_cannot_be_swapped(self):
        for text, field, proposed, evidence in [
            ("Синий", "color", "Белый", "Синий"),
            ("Цвет СИНИЙ.", "color", "Белый", "Цвет СИНИЙ"),
            ("false", "wrap", "true", "false"),
            ("TRUE", "wrap", "false", "TRUE"),
            ("standard", "note", "vip", "standard"),
            ("Размер XL", "color", "L", "L"),
        ]:
            packet = request(text)
            packet["fields"][3]["values"].extend(["XL", "L"])
            packet["fields"][-1]["codes"] = ["standard", "vip"]
            with self.subTest(text=text), self.assertRaises(ValueError):
                reasoning.checked(packet, update(change(field, proposed, evidence)), 1)

    def test_flexion_and_explicit_correction_remain_available(self):
        for text, part in [("Синего цвета", "Синего"), ("Не белый, синий", "синий")]:
            packet = request(text)
            result = reasoning.checked(packet, update(change("color", "Синий", part)), 1)
            self.assertEqual(result.patch, {"color": "Синий"})

    def test_fraction_range_percent_or_sign_is_not_a_quantity(self):
        for text, evidence in [
            ("2%", "2%"), ("2 %", "2"), ("1/2", "1"), ("1/2", "2"),
            ("2–4", "2"), ("2 - 4", "4"), ("2…4", "2"), ("1:2", "2"),
            ("−2 штуки", "−2 штуки"), ("2.5", "2."), ("1 000", "1"),
            ("Скидка 2%", "Скидка 2%"), ("2 ‰", "2"),
        ]:
            raw = "1" if evidence == "1" else "4" if evidence == "4" else "2"
            with self.subTest(text=text, evidence=evidence), self.assertRaises(ValueError):
                reasoning.checked(request(text), update(change("count", raw, evidence)), 1)

    def test_number_words_are_allowed_alongside_other_numbers(self):
        packet = request("К 15 часам две штуки")
        result = reasoning.checked(packet, update(change("count", "2", "две")), 1)
        self.assertEqual(result.patch, {"count": 2})

    def test_right_half_of_a_grouped_number_is_not_a_quantity(self):
        data = request("1 234")
        data["fields"][0]["max"] = 5000
        with self.assertRaises(ValueError):
            reasoning.checked(data, update(change("count", "234", "234")), 1)

    def test_rejected_update_never_changes_previously_confirmed_data(self):
        packet = request("Синий", facts={"color": "Синий"})
        propose = Mock(return_value=update(change("color", "Белый", "Синий")))
        verify = Mock(return_value=True)
        result = reasoning.interpret(packet, propose, verify=verify, priced=True)
        self.assertEqual((result.intent, result.patch), ("handoff", {}))
        self.assertEqual(packet["facts"], {"color": "Синий"})
        verify.assert_not_called()


class ResponseTests(TestCase):
    def test_duplicate_keys_rejected_before_selecting_an_answer(self):
        reply = response(answer())
        text = reply["output"][0]["content"][0]
        text["text"] = text["text"].replace('"value":', '"value":"other","value":')
        with self.assertRaises(ValueError):
            openai_provider._answer(reply, ("intent", "ask", "changes"))

    @patch.object(openai_provider, "HTTPSConnection")
    def test_duplicate_envelope_is_rejected(self, factory):
        http = factory.return_value.getresponse.return_value
        http.status = 200
        data = json.dumps(response(answer()))
        http.read.return_value = data.replace('"status":', '"status":"failed","status":', 1).encode()
        with self.assertRaises(ValueError):
            openai_provider._post(b"{}", "synthetic")
        factory.return_value.close.assert_called_once()
