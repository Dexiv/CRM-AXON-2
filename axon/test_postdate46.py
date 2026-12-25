"""3.2.1–4. Date proposals after submission, without API calls or writes."""
import json
from unittest import TestCase
from unittest.mock import patch

from .core import post_intent as reader
from .test_calendar37 import PACKET


def edit(value, evidence, *, intent="change", field="begin"):
    return dict(intent=intent, ask="3", changes=[dict(field=field, value=value, evidence=evidence)])


class PostDates(TestCase):
    def test_message_day_and_original_day_are_distinct(self):
        for phrase, token, expected in (
            ("сегодня", "@D0", "2027-12-01"), ("эртең", "@D1", "2027-12-02"),
            ("day after tomorrow", "@D2", "2027-12-03"), ("через 31 день", "@D31", "2028-01-01"),
            ("in one year", "@Y1", "2028-12-01"), ("на день позже", "+1D", "2028-02-29"),
        ):
            with self.subTest(phrase=phrase):
                data = dict(PACKET, text=phrase)
                with patch.object(reader.model_transport, "_invoke", return_value=edit(token,phrase)) as model:
                    result = reader.interpret(data)
                self.assertEqual(model.call_count, 2)
                self.assertEqual(result.patch, {"begin":expected})
                self.assertEqual(data["cases"][0]["facts"]["begin"], "2028-02-28")

    def test_after_midnight_selector_uses_original_turn_without_sending_its_day(self):
        data = dict(PACKET, text="№3", previous="Перенесите начало на завтра",
                    previous_today="2027-12-31", today="2028-01-01")
        vote = edit("@D1", "завтра", intent="estimate")
        with patch.object(reader.model_transport, "_invoke", return_value=vote):
            result = reader.interpret(data)
        self.assertEqual((result.intent, result.patch), ("estimate", {"begin":"2028-01-01"}))
        for verification in (False, True):
            wire = json.loads(reader.request(data, "mock", verification))
            self.assertNotIn("previous_today", json.loads(wire["input"]))
            self.assertIn("@D1", wire["instructions"])
        del data["previous_today"]
        with self.assertRaises(ValueError):
            reader.parse(vote, data)

    def test_same_date_with_different_bases_or_words_is_not_agreement(self):
        data = dict(PACKET, text="Перенос на завтра или позже", today="2028-02-28")
        for second in (edit("+1D", "на завтра"), edit("@D1", "позже")):
            with self.subTest(second=second), patch.object(reader.model_transport, "_invoke",
                    side_effect=[edit("@D1","завтра"), second]):
                result = reader.interpret(data)
                self.assertEqual((result.intent, result.patch), ("clarify", {}))

    def test_bad_evidence_or_invalid_day_never_produces_a_patch(self):
        for text, excerpt, token in (
            ("послезавтра", "завтра", "@D1"), ("завтра", "завтра", "+1D"),
            ("завтра", "завтра", "2028-02-25"), ("завтра", "завтра", "2027-12-02"),
            ("завтра или завтра", "завтра", "@D1"), ("через 12 дней", "2 дней", "@D2"),
            ("in 2 days", "in 2 days", "@D1"), ("№3 изменить", "3 изменить", "@D3"),
            ("@D1", "@D1", "@D1"), ("неизвестно", "неизвестно", "@D366"),
            ("@D1", "D1", "@D1"), ("in 2.5 days", "5 days", "@D5"),
            ("перенести", "перенести", "@D01"), ("через год", "через год", "@Y1"),
            ("12.05.2028", "12", "2028-02-12"), ("№3 изменить", "№3 изменить", "2028-02-03"),
            ("24 февраля 2029", "24 февраля", "2028-02-24"),
            ("24 февраля", "24 февраля", "2028-05-24"), ("25 февраля", "25 февраля", "2028-02-24"),
        ):
            with self.subTest(text=text, token=token), self.assertRaises(ValueError):
                reader.parse(edit(token,excerpt), dict(PACKET, text=text, today="2028-02-29"))

    def test_original_month_or_full_calendar_date(self):
        for text in ("24 февраля", "February 24", "24.02", "24/02/2028", "2028-02-24"):
            vote = edit("2028-02-24", text)
            self.assertEqual(reader.parse(vote, dict(PACKET,text=text)).patch, {"begin":"2028-02-24"})

    def test_unbound_prior_turn_or_non_date_cannot_supply_an_anchor(self):
        data = dict(PACKET, text="завтра", previous="тоже завтра", previous_today=PACKET["today"])
        with self.assertRaises(ValueError):
            reader.parse(edit("@D1","завтра"), data)
        data = dict(PACKET, text="завтра", fields=[dict(id="units",type="number",min=0,max=5)])
        with self.assertRaises(ValueError):
            reader.parse(edit("@D1","завтра",field="units"), data)

    def test_two_boundaries_need_separate_time_expressions(self):
        first = edit("@D1", "завтра")
        first["changes"].extend(edit("@D2","завтра",field="finish")["changes"])
        with self.assertRaises(ValueError):
            reader.parse(first, dict(PACKET, text="завтра"))
        first["changes"][1]["evidence"] = "через 2 дня"
        result = reader.parse(first, dict(PACKET, text="начало завтра, конец через 2 дня"))
        self.assertEqual(result.patch, {"begin":"2027-12-02", "finish":"2027-12-03"})
