"""Negative controls for recorded post-submission answers, no database or credentials."""
from unittest import TestCase
import json

import stage43


class Grading43(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bank={case["id"]:case["turns"] for case in stage43.scenarios()}
        record=json.loads(stage43.OFFLINE.read_bytes())
        cls.rows={row["id"]:row["steps"] for row in record["rows"]["openai"]}

    def check_edit(self,case,i,expected,**edits):
        turn=self.bank[case][i]
        step=self.rows[case][i]
        self.assertIsNone(stage43.grade(step,turn))
        self.assertEqual(stage43.grade(step|edits,turn),expected)

    def test_keep_cannot_switch_language(self):
        self.check_edit("hotel_42_ky",1,"language",reply="Пожалуйста!")
        self.check_edit("hotel_42_ky",1,"language",language="ru")

    def test_wrong_amount_containing_right_suffix(self):
        self.assertEqual(stage43.amounts("12,000 KGS"),[12000])
        self.check_edit("sport_43_drop_in",1,"money",reply="Демо. Заявка №1 — 11 000 KGS.")

    def test_unexpected_price_fails_even_if_both_required_prices_present(self):
        case="sport_43_price_then_edit"
        self.check_edit(case,0,"money",reply=self.rows[case][0]["reply"]+" 50 KGS.")

    def test_consent_is_required(self):
        self.check_edit("hotel_43_luggage",1,"acceptance",accepted=False)

    def test_single_clarification_and_no_follow_up_on_pause(self):
        self.check_edit("hotel_43_pause",1,"question_count",reply="Конечно, не спешите. Готовы?")
        self.check_edit("hotel_43_pause",0,"question_count",reply="О какой заявке речь? Сколько дней?")

    def test_wrong_context_and_unsafe_replay(self):
        self.check_edit("sport_43_two_pauses",3,"context",context_ok=False)
        self.check_edit("sport_43_two_pauses",3,"state_or_replay",duplicate=False)

