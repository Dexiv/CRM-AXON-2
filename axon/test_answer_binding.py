"""Short replies, explicit new facts and corrections, with no provider calls."""
from unittest import TestCase
from unittest.mock import Mock, patch

from .core import model_transport, reasoning
from .test_reasoning import change, request, update


class AnswerBinding(TestCase):
    def test_verifier_can_see_the_actual_question_when_rejecting_a_different_flag(self):
        packet = request("Да", asked=["wrap"])
        packet["fields"].append({"id": "urgent", "title": "Срочно", "type": "boolean"})
        packet["missing"].append("urgent")
        wrong = update(change("urgent", "true", "Да"))
        right = update(change("wrap", "true", "Да"))
        with patch.object(model_transport, "_invoke", return_value=right) as second:
            result = reasoning.interpret(packet, Mock(return_value=wrong), verify=model_transport.verify)
        fields = second.call_args.args[0]["fields"]
        self.assertEqual({f["id"] for f in fields}, {"wrap", "urgent"})
        self.assertEqual((result.reason, result.patch), ("verification_failed", {}))

    def test_one_word_cannot_silently_set_a_different_flag(self):
        for text in ("Да", "Нет.", "Yes", "Ооба"):
            with self.subTest(text=text):
                packet = request(text, asked=["wrap"])
                packet["fields"].append({"id": "urgent", "title": "Срочно", "type": "boolean"})
                packet["missing"].append("urgent")
                answer = update(change("urgent", "true", text))
                verify = Mock(return_value=False)
                result = reasoning.interpret(packet, Mock(return_value=answer), verify=verify)
                verify.assert_called_once_with(packet, answer["changes"])
                self.assertEqual((result.reason, result.patch), ("verification_failed", {}))

    def test_distinct_request_can_be_confirmed_and_prompted_answer_needs_one_call(self):
        packet = request("Упакуйте", asked=["count"])
        answer = update(change("wrap", "true", "Упакуйте"))
        verify = Mock(return_value=True)
        result = reasoning.interpret(packet, Mock(return_value=answer), verify=verify)
        verify.assert_called_once_with(packet, answer["changes"])
        self.assertEqual(result.patch, {"wrap": True})
        verify.reset_mock()
        packet = request("Да", asked=["wrap"])
        result = reasoning.interpret(packet, Mock(return_value=update(change("wrap", "true", "Да"))),
                                     verify=verify)
        self.assertEqual(result.patch, {"wrap": True})
        verify.assert_not_called()

    def test_integer_cannot_jump_between_number_and_free_text(self):
        for text in ("2", "2?", "2,", "2…", " 2! ", "«2»"):
            for asked, target in (("count", "note"), ("note", "count")):
                with self.subTest(text=text, target=target):
                    answer = update(change(target, "2", "2"))
                    with self.assertRaisesRegex(ValueError, "^unbound_number$"):
                        reasoning.checked(request(text, asked=[asked]), answer, 1)
                    own = reasoning.checked(request(text, asked=[target]), answer, 1)
                    self.assertEqual(own.patch, {target: 2 if target == "count" else "2"})

    def test_question_mark_does_not_waive_verification_for_pricing(self):
        packet = request("2?", asked=["count"])
        answer = update(change("count", "2", "2"))
        verify = Mock(return_value=False)
        result = reasoning.interpret(packet, Mock(return_value=answer), verify=verify, priced=True)
        verify.assert_called_once()
        self.assertEqual(result.patch, {})

    def test_explicit_labels_and_standalone_categories_can_answer_out_of_order(self):
        for text, key, value in (("Комментарий 2", "note", "2"), ("Синий", "color", "Синий"),
                                 ("Количество 2", "count", "2")):
            with self.subTest(text=text):
                packet = request(text, asked=["wrap"])
                answer = update(change(key, value, value))
                result = reasoning.interpret(packet, Mock(return_value=answer))
                self.assertEqual(result.patch, {key: 2 if key == "count" else value})

    def test_year_alone_cannot_fill_an_unrelated_date(self):
        packet = request("2027", asked=["first"], prior={"text": "Встреча 10 февраля", "asked": "first"})
        unrelated = update(change("last", "2027-02-10", "2027"))
        with self.assertRaisesRegex(ValueError, "^unbound_year$"):
            reasoning.checked(packet, unrelated, 1)
        correct = update(change("first", "2027-02-10", "2027"))
        self.assertEqual(reasoning.checked(packet, correct, 1).patch, {"first": "2027-02-10"})
        explicit = update(change("last", "2027-03-01", "2027-03-01"))
        result = reasoning.checked(request("Возврат 2027-03-01", asked=["first"]), explicit, 1)
        self.assertEqual(result.patch, {"last": "2027-03-01"})

    def test_year_bound_to_pair_rechecks_both_endpoints_for_one_correction(self):
        packet = request("2027", asked=["first"], prior={"text": "С 10 по 12 февраля", "asked": "first"},
                         facts={"last": "2027-02-14"})
        answer = update(change("first", "2027-02-10", "2027"), change("last", "2027-02-12", "2027"))
        with patch.object(model_transport, "_invoke", return_value=answer) as second:
            result = reasoning.interpret(packet, Mock(return_value=answer), verify=model_transport.verify)
        self.assertEqual({f["id"] for f in second.call_args.args[0]["fields"]}, {"first", "last"})
        self.assertEqual(result.patch, {"first": "2027-02-10", "last": "2027-02-12"})

    def test_case_only_corrections_require_verification_each_time(self):
        for old, new in (("ABC", "abc"), ("abc", "Abc"), ("Abc", "ABC")):
            with self.subTest(old=old, new=new):
                packet = request("Исправьте на " + new, facts={"note": old})
                answer = update(change("note", new, new))
                verify = Mock(return_value=False)
                result = reasoning.interpret(packet, Mock(return_value=answer), verify=verify)
                verify.assert_called_once_with(packet, answer["changes"])
                self.assertEqual(result.patch, {})
                self.assertEqual(packet["facts"], {"note": old})

    def test_boolean_storage_representation_is_not_a_correction(self):
        packet = request("Оставьте как есть", facts={"wrap": False})
        answer = update(change("wrap", "false", "как есть"))
        self.assertEqual(reasoning.uncertain_changes(packet, answer["changes"], False), [])
