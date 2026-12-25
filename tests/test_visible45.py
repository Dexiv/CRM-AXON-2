"""Read-only replay and mutations of the revised 0.44 display fixtures."""
import json
from pathlib import Path
from unittest import TestCase, main

from journey44 import scenarios
from visible45 import valid_question, valid_quote, visible


def _rows(name):
    path = Path(__file__).resolve().parents[1] / "outputs" / "pilot" / name
    return json.loads(path.read_bytes())["rows"]


class Visible45(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {c["id"]: c for c in scenarios()}
        cls.rows = _rows("repeatOffline44.json")
        cls.steps = {r["id"]: r["steps"] for r in cls.rows["openai"]}

    def test_revised_journeys_and_recorded_variants(self):
        for record in (self.rows, _rows("recheck44.json")):
            for provider, rows in record.items():
                self.assertEqual([r["id"] for r in rows], list(self.cases))
                for row in rows:
                    for index, step in enumerate(row["steps"]):
                        with self.subTest(provider=provider, case=row["id"], index=index):
                            self.assertEqual(visible(self.cases[row["id"]], step), step["mode"] == "auto")
        self.assertEqual(sum(map(len, self.steps.values())), 35)

    def test_false_positives_from_44(self):
        for key, index, old, new in (
            ("hotel_44_return", 0, "Когда планируете заехать?", "Сколько взрослых?"),
            ("sport_44_class", 1, "Йога", "Бокс"),
            ("hotel_44_return", 1, "За номер за ночь", "За занятие"),
            ("hotel_44_return", 2, "нет.", "нет. Доплата 500 сом."),
            ("hotel_44_return", 2, "нет.", "нет. Бронь подтверждена."),
            ("sport_44_class", 3, "KGS.", "KGS. Бронь подтверждена."),
        ):
            with self.subTest(case=key, new=new):
                step = self.steps[key][index]
                self.assertTrue(visible(self.cases[key], step))
                self.assertIn(old, step["reply"])
                edited = dict(step, reply=step["reply"].replace(old, new))
                self.assertFalse(visible(self.cases[key], edited))

    def test_every_step_rejects_extra_claims(self):
        for key, steps in self.steps.items():
            for step in steps:
                with self.subTest(case=key, kind=step["step"]):
                    edited = dict(step, reply=step["reply"] + " Действует скидка 10%.")
                    self.assertFalse(visible(self.cases[key], edited))

    def test_question_must_be_missing_and_match_the_audit(self):
        case = self.cases["hotel_44_return"]
        step = self.steps[case["id"]][0]
        reply = "Сколько взрослых приедет?"
        self.assertTrue(valid_question("hotel", "adults", reply))
        self.assertFalse(valid_question("sport", "adults", reply))
        self.assertFalse(visible(case, dict(step, asked="adults", reply=reply)))
        self.assertFalse(visible(case, dict(step, asked="check_out")))
        self.assertFalse(valid_question("hotel", "unknown", None))

    def test_reject_changed_values_and_wrong_next_action(self):
        for key, index, old, new in (
            ("hotel_44_return", 1, "05.03.2027", "04.03.2027"),
            ("hotel_44_return", 1, "5 000 KGS", "7 000 KGS"),
            ("hotel_44_return", 1, "10 000 KGS", "10 000 USD"),
            ("hotel_44_return", 3, "15 000 KGS", "10 000 KGS"),
            ("hotel_44_return", 4, "№1", "№11"),
            ("sport_44_budget", 0, "8 занятий", "6 занятий"),
            ("sport_44_budget", 2, "меньше", "больше"),
            ("sport_44_class", 1, "slot-1", "slot-11"),
            ("sport_44_class", 4, "— 4.", "— 14."),
            ("sport_44_class", 6, "Пока действует исходная заявка.", "Изменение применено."),
            ("hotel_44_number", 2, "Запрос не выполнен.", "Запрос выполнен."),
        ):
            with self.subTest(case=key, new=new):
                step = self.steps[key][index]
                self.assertIn(old, step["reply"])
                edited = dict(step, reply=step["reply"].replace(old, new))
                self.assertFalse(visible(self.cases[key], edited))
        original = self.steps["hotel_44_return"][1]
        self.assertFalse(valid_quote("hotel", original["facts"], original["reply"], replacement=True))

    def test_single_unit_and_fixture_boundaries(self):
        one = dict(service="yoga", participants=1, kind="class", session_id="slot-1")
        action = "Если всё подходит, подтвердите отправку заявки."
        reply = ("Демо · Йога. Участников — 1. Код занятия — slot-1. "
                 "Одно занятие на участника. Итого 500 KGS. " + action)
        self.assertTrue(valid_quote("sport", one, reply))
        for changes in ({"participants": True}, {"session_id": "slot-2"}, {"service": "swimming"}):
            self.assertFalse(valid_quote("sport", one | changes, reply))
        over = reply.replace("— 1.", "— 5.").replace(". Итого 500", " — 500 KGS. Итого 2 500")
        self.assertFalse(valid_quote("sport", dict(one, participants=5), over))
        stay = dict(self.steps["hotel_44_return"][1]["facts"], check_in="2027-03-14", check_out="2027-03-15")
        reply = ("Демо · Twin. Заезд 14.03.2027, выезд 15.03.2027. Номеров — 1, взрослых — 2, "
                 "без детей. За номер за ночь, два взрослых. Итого 5 000 KGS. " + action)
        self.assertTrue(valid_quote("hotel", stay, reply))
        self.assertFalse(valid_quote("hotel", dict(stay, rooms=True), reply))
        self.assertFalse(valid_quote("hotel", dict(stay, guest_count=3), reply))
        self.assertFalse(valid_quote("hotel", dict(stay, check_in="2027-03-32"), reply))
        closed = dict(stay, check_in="2027-03-15", check_out="2027-03-16")
        closed_reply = reply.replace("15.03", "16.03").replace("14.03", "15.03")
        self.assertFalse(valid_quote("hotel", closed, closed_reply))


if __name__ == "__main__":
    main()
