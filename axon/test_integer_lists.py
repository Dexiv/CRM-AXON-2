"""Independent of the sales profile. No provider, database or network."""
from datetime import date
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from .core import model_transport, reasoning
from .test_reasoning import FIELDS, change, request, update


def sample(text, *, asked=(), facts=None):
    context = dict(fields=FIELDS, private=[], missing=["note"], facts=facts or {}, asked=asked)
    rules = {"integer_lists": {"note": {"min": 0, "max": 17, "max_items": 3}},
             "codes": {"note": ["empty"]}}
    return reasoning.packet(text, context, rules, date(2027, 1, 2), {})


def proposed(value, evidence):
    return update(change("note", value, evidence))


class IntegerLists(TestCase):
    def test_new_spoken_attribute_never_accepts_truncated_or_competing_counts(self):
        def extract(text, claim):
            packet = dict(sample(text), missing=["note", "color"], quote_intake=True)
            return reasoning.checked(packet, update(change("note", "6", claim),
                                                    change("color", "Синий", "синий")), 1)

        self.assertEqual(extract("Размер шесть, цвет синий", "шесть").patch["note"], "6")
        for text, claim in (("Размер шесть или семь, синий", "шесть"), ("Размер шесть, семь, синий", "шесть"),
                            ("Размер шесть, 7, синий", "шесть"), ("Размер шестнадцать, синий", "шест"),
                            ("Размер семь, синий", "семь")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                extract(text, claim)

    def test_spoken_value_requires_full_answer_and_two_agreeing_reads(self):
        for text in ("Ему шесть.", "She is six", "Алты жашта"):
            data=sample(text,asked=["note"])
            result=proposed("6",text)
            self.assertEqual(reasoning.interpret(data,lambda packet:result).intent,"handoff")
            with patch.object(model_transport,"_invoke",return_value=proposed("7",text)):
                self.assertFalse(model_transport.verify_priced(data,result["changes"]))
            with patch.object(model_transport,"_invoke",return_value=result):
                self.assertTrue(model_transport.verify_priced(data,result["changes"]))
        for data,raw,span in ((sample("Six"),"6","Six"),
            (sample("Five or six?",asked=["note"]),"6","six"),
            (sample("Six",asked=["note"],facts={"note":"7"}),"6","Six"),
            (sample("Six",asked=["note"]),"6,6","Six")):
            with self.assertRaises(ValueError):
                reasoning.checked(data,proposed(raw,span),1)

    def test_full_value_including_repetitions_and_zero(self):
        for excerpt, value in [("4 и 9", "4,9"), ("0, 17, 0", "0,17,0"),
                               ("по 6 и 6", "6,6"), ("пусто", "empty")]:
            result = reasoning.checked(sample("Значения " + excerpt), proposed(value, excerpt), 1)
            self.assertEqual(result.patch, {"note": value})
        with self.assertRaisesRegex(ValueError, "invented_text"):
            reasoning.checked(request("4 и 9"), proposed("4,9", "4 и 9"), 1)

    def test_rejects_missing_digits_bad_codes_and_fragments(self):
        for text, evidence, value in [
            ("17", "7", "7"), ("14", "1", "1"), ("4 и 9", "4 и 9", "4"),
            ("4 и 9", "4 и 9", "9,4"), ("4 и 4", "4 и 4", "4"), ("4", "4", "4,4"),
            ("4, 9", "4", "4"), ("4, 9", "9", "9"), ("4,9", "4,9", "4,9"),
            ("4 с 9", "4 с 9", "empty"), ("нет 9", "нет 9", "empty"), ("-", "-", "empty"),
            ("1, 2, 3, 4", "1, 2, 3, 4", "1,2,3,4"), ("18", "18", "18"),
            ("04", "04", "04"), ("5 и 7", "5 и 7", "5, 7"), ("нет", "нет", "none"),
            ("от 2–5", "2–5", "2,5"), ("-4", "4", "4"), ("+4", "4", "4"),
            ("4 %", "4", "4"), ("4.5", "4", "4"), ("7/12", "12", "12"),
            ("7:10", "7:10", "7,10"), ("2027-04-15", "15", "15"), ("A7", "7", "7"),
        ]:
            with self.subTest(text=text, value=value), self.assertRaises(ValueError):
                reasoning.checked(sample(text, asked=["note"]), proposed(value, evidence), 1)

    def test_single_number_needs_bound_question(self):
        answer = proposed("7", "7")
        with self.assertRaisesRegex(ValueError, "unbound_number"):
            reasoning.checked(sample("7"), answer, 1)
        self.assertEqual(reasoning.checked(sample("7", asked=["note"]), answer, 1).patch, {"note": "7"})

    def test_code_requires_accounting_for_numbers_outside_the_negative(self):
        with self.assertRaisesRegex(ValueError, "list_code_conflict"):
            reasoning.checked(sample("Нет, значение 7"), proposed("empty", "Нет"), 1)
        record = update(change("count", "2", "2"), change("note", "empty", "пусто"))
        self.assertEqual(reasoning.checked(sample("2 участника, пусто"), record, 1).patch,
                         {"count": 2, "note": "empty"})

    def test_withdrawal_does_not_explain_away_an_unassigned_number(self):
        excerpt = "Уберите общее число, с нами ребёнок 6 лет"
        data = sample(excerpt + ". Без детей не поедем.", facts={"count": 2})
        record = update(change("count", None, excerpt), change("note", "empty", "Без детей"))
        with self.assertRaisesRegex(ValueError, "list_code_conflict"):
            reasoning.checked(data, record, 1)

    def test_replacement_requires_complete_evidence_and_second_reading(self):
        data = sample("Исправьте на 4 и 8", facts={"note": "4,7"})
        verify = Mock(return_value=True)
        result = reasoning.interpret(data, Mock(return_value=proposed("4,8", "4 и 8")), verify=verify)
        verify.assert_called_once()
        self.assertEqual(result.patch, {"note": "4,8"})
        self.assertEqual(data["facts"], {"note": "4,7"})
        with self.assertRaises(ValueError):
            reasoning.checked(sample("Замените последнее на 8", facts=data["facts"]), proposed("4,8", "8"), 1)

    def test_only_declared_fields_get_extra_instructions(self):
        for phase in (False, True, "complete"):
            body, _ = model_transport._request(sample("тест"), "mock", verification=phase)
            wire = json.loads(body)
            self.assertIn(model_transport._LISTS, wire["instructions"])
            self.assertEqual(json.loads(wire["input"])["fields"][-1]["integer_list"]["max_items"], 3)
            plain, _ = model_transport._request(request("тест"), "mock", verification=phase)
            self.assertNotIn(model_transport._LISTS, json.loads(plain)["instructions"])
        data = sample("тест")
        data["fields"][-1]["integer_list"]["extra"] = "private"
        with self.assertRaises(ValueError):
            model_transport._request(data, "mock")

    def test_two_readings_cannot_slide_along_repeated_numbers(self):
        data = sample("А 6 и 6 и 6 Б")
        first = proposed("6,6", "А 6 и 6")
        second = proposed("6,6", "6 и 6 Б")
        with patch.object(model_transport, "_invoke", return_value=second):
            self.assertFalse(model_transport.verify_priced(data, first["changes"]))

