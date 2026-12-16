"""Offline tests of the model boundary. Every proposal and second reading is synthetic."""
from copy import deepcopy
from datetime import date
from unittest import TestCase
from unittest.mock import Mock

from .core import reasoning


FIELDS = [
    {"id": "count", "title": "Участники", "type": "number", "min": 1, "max": 8},
    {"id": "first", "title": "Начало", "type": "date"},
    {"id": "last", "title": "Окончание", "type": "date"},
    {"id": "color", "title": "Цвет", "type": "choice", "values": ["Синий", "Белый"]},
    {"id": "wrap", "title": "Упаковать", "type": "boolean"},
    {"id": "note", "title": "Примечание", "type": "text", "max_length": 30},
]


def request(text, *, facts=None, asked=(), prior=None):
    context = {"fields": deepcopy(FIELDS), "private": [], "facts": facts or {},
               "asked": list(asked), "missing": [s["id"] for s in FIELDS if s["id"] not in (facts or {})]}
    return reasoning.packet(text, context, {}, date(2027, 1, 2), {}, prior)


def change(key, value, evidence):
    return {"field": key, "value": value, "evidence": evidence}


def update(*changes, ask=""):
    return {"intent": "update", "changes": list(changes), "ask": ask}


class ContextTests(TestCase):
    def test_question_cannot_identify_an_unlabelled_quantity(self):
        for text in ("2. Где вход?", "Где вход; 2", "Где вход? 2", "Где вход？2"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "unbound_number"):
                reasoning.checked(request(text), update(change("count", "2", "2")), 1)

    def test_only_public_fields_and_matching_facts_are_shared(self):
        fields = deepcopy(FIELDS)
        fields[0]["internal"] = "hidden"
        for key in ("price", "phone", "extra"):
            fields.append({"id": key, "type": "text", "title": key, "max_length": 30})
        context = {"fields": fields, "private": ["extra"],
                   "facts": {"price": "700", "phone": "hidden", "extra": "hidden", "count": 9,
                             "wrap": False, "unknown": "hidden"},
                   "missing": ["price", "phone", "extra", "count", "note"], "asked": ["extra", "count", "wrap"]}
        guidance = {"instructions": "Уточни состав.", "field_guidance": {"count": "Всего", "extra": "hidden"},
                    "codes": {"note": ["empty"], "phone": ["hidden"]}}
        packet = reasoning.packet("Ответ", context, guidance, date(2027, 1, 2),
                                  {"status": "expired", "summary": "hidden"})
        self.assertEqual(packet["fields"], [*FIELDS[:-1], {**FIELDS[-1], "codes": ["empty"]}])
        self.assertEqual(packet["facts"], {"wrap": False})
        self.assertEqual(packet["missing"], ["count", "note"])
        self.assertEqual(packet["asked"], ["count"])
        self.assertEqual(packet["field_guidance"], {"count": "Всего"})
        self.assertEqual(packet["instructions"], guidance["instructions"])
        self.assertEqual(packet["today"], "2027-01-02")
        self.assertEqual(packet["origin"], "")
        self.assertNotIn("hidden", str(packet))

    def test_origin_requires_approval_and_has_a_length_limit(self):
        context = {"fields": [], "missing": [], "asked": [], "private": [], "facts": {}}
        for status in ("approved", "unknown", "pending"):
            with self.subTest(status=status):
                packet = reasoning.packet("Вопрос", context, {}, date(2027, 1, 2),
                                          {"status": status, "summary": "x" * 1500, "url": "hidden"})
                self.assertEqual(packet["origin"], "x" * 1000 if status == "approved" else "")

    def test_one_year_may_complete_two_dates_only_after_matching_question(self):
        prior = {"text": "С 10 по 12 февраля", "asked": "first"}
        answer = update(change("first", "2027-02-10", "2027"), change("last", "2027-02-12", "2027"))
        for asked in ((), ("last",), ("first", "last")):
            packet = request("2027", asked=asked, prior=prior)
            self.assertNotIn("clarification", packet)
            with self.assertRaises(ValueError):
                reasoning.checked(packet, answer, 1)
        packet = request("2027", asked=["first"], prior=prior)
        check = Mock(return_value=True)
        result = reasoning.interpret(packet, Mock(return_value=answer), verify=check, priced=True)
        self.assertEqual(result.patch, {"first": "2027-02-10", "last": "2027-02-12"})
        self.assertEqual(result.spans, {"first": (0, 4), "last": (0, 4)})
        check.assert_called_once_with(packet, answer["changes"])


class EvidenceTests(TestCase):
    def test_rejects_unknown_ambiguous_or_unsupported_changes(self):
        for text, key, raw, source in [
            ("Синий", "price", "700", "Синий"),
            ("Синий", "color", "Зелёный", "Синий"),
            ("Синий", "note", "Отправлено", "Синий"),
            ("Синий", "color", "Синий", "синий"),
            ("Синий или Синий", "color", "Синий", "Синий"),
            ("Да", "wrap", "1", "Да"),
            ("2", "count", "2", "2"),
            ("12 человек", "count", "2", "2"),
            ("2,5 кг", "count", "2", "2"),
            ("-2 человека", "count", "2", "2"),
            ("2%", "count", "2", "2"),
            ("2 человека", "count", "3", "2 человека"),
            ("9 человек", "count", "9", "9"),
            ("10 февраля", "first", "2027-02-10", "10 февраля"),
            ("10 февраля 2027", "first", "2027-02-11", "10 февраля 2027"),
            ("10.02.2027", "first", "2027-03-10", "10.02.2027"),
            ("29.02.2027", "first", "2027-02-29", "29.02.2027"),
        ]:
            with self.subTest(text=text, key=key, value=raw):
                with self.assertRaises(ValueError):
                    reasoning.checked(request(text), update(change(key, raw, source)), 1)

    def test_malformed_or_overlapping_changes_reject_the_whole_answer(self):
        color = change("color", "Синий", "Синий")
        for answer in [
            {**update(color), "discount": "10"}, update(), update(color, color),
            update(color, ask="color"), update(color, ask="price"),
            update(color, change("note", "Синий", "Синий цвет")),
            update(color, change("count", 2, "2")), update(color, {**color, "execute": True}),
            {"intent": "book", "changes": [], "ask": ""},
            {"intent": "handoff", "changes": [color], "ask": ""},
        ]:
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                reasoning.checked(request("Синий цвет, 2 шт"), answer, 1)

    def test_unicode_offsets_normalized_values_and_next_question(self):
        text = "🎁 Синий, упакуйте, две штуки"
        answer = update(change("color", "Синий", "Синий"), change("count", "2", "две"),
                        change("wrap", "true", "упакуйте"), ask="note")
        result = reasoning.checked(request(text), answer, 1)
        self.assertEqual(result.patch, {"color": "Синий", "count": 2, "wrap": True})
        self.assertIs(result.patch["wrap"], True)
        self.assertEqual(result.ask, "note")
        for item in answer["changes"]:
            start, end = result.spans[item["field"]]
            self.assertEqual(text[start:end], item["evidence"])


class CostAndCorrectionTests(TestCase):
    def test_short_answer_to_one_question_needs_only_one_call(self):
        packet = request("2", asked=["count"])
        proposal = Mock(return_value=update(change("count", "2", "2")))
        verify = Mock(return_value=False)
        result = reasoning.interpret(packet, proposal, priced=True, verify=verify)
        self.assertEqual(result.patch, {"count": 2})
        proposal.assert_called_once_with(packet)
        verify.assert_not_called()

    def test_number_in_a_sentence_can_describe_something_else_even_after_question(self):
        for asked in ((), ("count",), ("first",)):
            with self.subTest(asked=asked):
                packet = request("Останемся на 2 ночи", asked=asked)
                answer = update(change("count", "2", "2"))
                verify = Mock(return_value=False)
                result = reasoning.interpret(packet, Mock(return_value=answer), priced=True, verify=verify)
                verify.assert_called_once_with(packet, answer["changes"])
                self.assertEqual((result.intent, result.patch), ("handoff", {}))

    def test_literal_substrings_and_unprompted_values_still_need_a_second_reading_for_prices(self):
        for text, key, raw, asked in [
            ("Не Синий, пожалуйста", "color", "Синий", ["color"]),
            ("Только не 2027-02-10", "first", "2027-02-10", ["first"]),
            ("Синий", "color", "Синий", []),
            ("2027-02-10", "first", "2027-02-10", ["last"]),
        ]:
            with self.subTest(text=text, asked=asked):
                packet = request(text, asked=asked)
                answer = update(change(key, raw, raw))
                verify = Mock(return_value=False)
                result = reasoning.interpret(packet, Mock(return_value=answer), priced=True, verify=verify)
                verify.assert_called_once_with(packet, answer["changes"])
                self.assertEqual((result.intent, result.patch), ("handoff", {}))

    def test_exact_prompted_values_and_short_numbers_avoid_extra_cost(self):
        for text, key, raw, expected in [
            ("  Синий  ", "color", "Синий", "Синий"),
            ("2027-02-10", "first", "2027-02-10", "2027-02-10"),
            ("2!", "count", "2", 2),
            ("2.", "count", "2", 2),
        ]:
            with self.subTest(text=text):
                packet = request(text, asked=[key])
                verify = Mock(return_value=False)
                answer = update(change(key, raw, raw))
                result = reasoning.interpret(packet, Mock(return_value=answer), priced=True, verify=verify)
                self.assertEqual(result.patch, {key: expected})
                verify.assert_not_called()

    def test_unpriced_draft_can_wait_for_review_but_replacement_requires_verification(self):
        answer = update(change("count", "3", "трое"))
        verify = Mock(return_value=True)
        result = reasoning.interpret(request("трое"), Mock(return_value=answer), verify=verify)
        self.assertEqual(result.patch, {"count": 3})
        verify.assert_not_called()
        packet = request("Исправьте, нас трое. Синий.", facts={"count": 2})
        more = update(*answer["changes"], change("color", "Синий", "Синий"))
        result = reasoning.interpret(packet, Mock(return_value=more), verify=verify)
        verify.assert_called_once_with(packet, answer["changes"])
        self.assertEqual(result.patch, {"count": 3, "color": "Синий"})
        self.assertEqual(packet["facts"], {"count": 2})

    def test_failed_or_missing_verification_drops_even_uncontested_fields(self):
        packet = request("Теперь true, Синий", facts={"wrap": False})
        answer = update(change("wrap", "true", "true"), change("color", "Синий", "Синий"))
        for verify in (None, Mock(return_value=False), Mock(side_effect=TimeoutError)):
            with self.subTest(verify=verify):
                proposal = Mock(return_value=answer)
                result = reasoning.interpret(packet, proposal, verify=verify)
                self.assertEqual((result.intent, result.patch), ("handoff", {}))
                proposal.assert_called_once()
                if verify is not None:
                    verify.assert_called_once()

    def test_provider_timeout_is_not_retried(self):
        proposal = Mock(side_effect=TimeoutError("sensitive"))
        result = reasoning.interpret(request("Вопрос"), proposal)
        self.assertEqual((result.intent, result.patch, result.reason), ("handoff", {}, "provider_error"))
        proposal.assert_called_once()

    def test_repair_reuses_clean_context_and_only_a_validation_code(self):
        packet = request("Синий", facts={"count": 2})
        original = deepcopy(packet)

        def propose(copy):
            if not copy["error"]:
                copy["facts"].clear()
                return update(change("note", "sensitive", "Синий"))
            return update(change("color", "Синий", "Синий"))

        provider = Mock(side_effect=propose)
        result = reasoning.interpret(packet, provider)
        self.assertEqual((result.attempts, result.patch), (2, {"color": "Синий"}))
        self.assertEqual(provider.call_args.args[0], {**original, "error": "invented_text"})
        self.assertEqual(packet, original)

    def test_third_proposal_cannot_spend_a_fourth_call_on_verification(self):
        for last in (update(), update(change("count", "2", "двое"))):
            provider = Mock(side_effect=[update(), update(), last])
            verify = Mock(return_value=True)
            result = reasoning.interpret(request("двое"), provider, priced=True, verify=verify)
            self.assertEqual((result.intent, result.patch, result.attempts), ("handoff", {}, 3))
            self.assertEqual(provider.call_count, 3)
            verify.assert_not_called()
