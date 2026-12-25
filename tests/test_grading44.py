"""Offline checks against false positive sales outcomes."""
import json
from unittest import TestCase
import recheck44 as repeat
from visible44 import visible


class Grade44(TestCase):
    def setUp(self):
        self.cases = {c["id"]:c for c in repeat.scenarios()}
        rows=json.loads(repeat.OFFLINE.read_bytes())["rows"]["openai"]
        self.steps={r["id"]:r["steps"] for r in rows}

    def tamper(self,key,i,original,substitute):
        case,step=self.cases[key],self.steps[key][i]
        self.assertTrue(visible(case,step,revised=True))
        self.assertIn(original,step["reply"])
        edited=dict(step,reply=step["reply"].replace(original,substitute))
        self.assertFalse(visible(case,edited,revised=True))

    def test_unit_price_even_if_total_still_correct(self):
        self.tamper("hotel_44_return",1,"5 000 KGS","7 000 KGS")

    def test_period_even_if_total_still_correct(self):
        self.tamper("hotel_44_return",1,"07.03.2027","09.03.2027")

    def test_unexpected_money_in_status(self):
        self.tamper("sport_44_budget",1,"№1","№1 за 1 KGS")

    def test_difference_direction(self):
        self.tamper("sport_44_budget",2,"меньше","больше")

    def test_change_not_a_substring(self):
        self.tamper("sport_44_budget",3,"— 4.","— 14.")

    def test_amount_does_not_override_unknown_scope(self):
        self.tamper("hotel_44_number",2,"Запрос","1 KGS. Запрос")

    def test_one_consent_not_two(self):
        key="hotel_44_return"
        step=self.steps[key][-1]
        self.assertIsNone(repeat.grade(self.cases[key],step,{}))
        for item in ({"history":["draft"]},{"receipt":False},{"consent":False}):
            edited=dict(step,saved=step["saved"]|item)
            self.assertEqual(repeat.grade(self.cases[key],edited,{}),"submission")

