"""Multiple literal profile options must not be silently reduced to the first match."""
from unittest import TestCase
from unittest.mock import Mock

from .core import reasoning
from .core.evidence import competing_options, complete_quantity_clause
from .test_reasoning import change, request, update


class CompetingOptions(TestCase):
    def test_qualifiers_on_either_side_of_a_count_cannot_be_clipped(self):
        for text, clipped in (("Точно двое, третья не идёт.", "третья"),
                              ("Not three; only two.", "three"),
                              ("Можно два. Не 3.", "3"), ("Келбейт төртөө, экөөбүз барабыз.", "төртөө")):
            with self.subTest(text=text):
                data = request(text, asked=["count"])
                result = reasoning.interpret(data, Mock(return_value=update(change("count", "3", clipped))),
                                             verify=Mock(return_value=True), priced=True)
                self.assertEqual((result.intent, result.patch, result.reason, result.attempts),
                                 ("handoff", {}, "invalid_response", 3))

    def test_repaired_quantity_needs_an_agreeing_reading_before_pricing(self):
        text = "Точно двое, третья не идёт."
        attempt = Mock(side_effect=[update(change("count", "3", "третья")),
                                    update(change("count", "2", "Точно двое"))])
        verify = Mock(return_value=True)
        result = reasoning.interpret(request(text, asked=["count"]), attempt, verify=verify, priced=True)
        self.assertEqual(attempt.call_args.args[0]["error"], "incomplete_quantity_clause")
        self.assertEqual(result.patch, {"count": 2})
        verify.assert_called_once()

    def test_clause_guard_preserves_dates_decimals_and_separate_questions(self):
        for text, span in (("05.04.2027", "04"), ("2,5", "2"), ("Нас двое. Сколько стоит?", "двое"),
                           ("Сначала трое, теперь нас двое.", "теперь нас двое")):
            offset = text.index(span)
            self.assertTrue(complete_quantity_clause(text, offset, offset + len(span)))

    def test_cropped_choice_cannot_skip_the_second_reading(self):
        for text in ("Синий или Белый?", "Синий/Белый", "Синий\nХотя нет, Белый"):
            with self.subTest(text=text):
                packet = request(text, asked=["color"])
                primary = update(change("color", "Синий", "Синий"))
                verify = Mock(return_value=False)
                result = reasoning.interpret(packet, Mock(return_value=primary), verify=verify)
                verify.assert_called_once_with(packet, primary["changes"])
                self.assertEqual((result.intent, result.patch, result.reason),
                                 ("handoff", {}, "verification_failed"))

    def test_correction_can_be_agreed_without_a_language_specific_dictionary(self):
        packet = request("Ａ → B")
        packet["fields"].append({"id": "other", "type": "choice", "title": "Other", "values": ["A", "B"]})
        answer = update(change("other", "B", "B"))
        verify = Mock(return_value=True)
        result = reasoning.interpret(packet, Mock(return_value=answer), verify=verify)
        verify.assert_called_once()
        self.assertEqual(result.patch, {"other": "B"})

    def test_repetition_substrings_and_longest_label_do_not_add_calls(self):
        spec = {"type": "choice", "values": ["S", "M", "L", "XL", "XL Plus"]}
        for text in ("XL Plus", "m M", "SOME", "XL", "S S", "Example"):
            self.assertFalse(competing_options(spec, text))
        self.assertTrue(competing_options(spec, "XL Plus / XL"))
        verify = Mock()
        result = reasoning.interpret(request("Синий, синий"), Mock(return_value=update(
            change("color", "Синий", "Синий"))), verify=verify)
        self.assertEqual(result.patch, {"color": "Синий"})
        verify.assert_not_called()

