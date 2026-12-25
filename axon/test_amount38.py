"""3.2.1–6. Submitted quantities, target evidence and consent via the web API."""
from datetime import timedelta
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Audit, Case, CaseEvent, Customer, Offer, Operation, RequestReading
from .test_api import Lab, accept, command
from .test_changes34 import LESSON, STAY
from .test_guard35 import read
from .test_model_transport import change


def amount(value, evidence, target=1, field="participants"):
    return read("change", target, [change(field, value, evidence)])


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class SubmittedAmounts(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))

    def sport(self, two=False):
        self.open("sport")
        self.first = self.send(accept(self.issue(LESSON)))["case_id"]
        if two:
            self.second = self.send(command("new_case"))["case_id"]
            fields = dict(kind="membership", service="yoga", participants=3)
            offer = self.send(command("quote", case_id=self.second, fields=fields))["offer"]
            self.send(accept(offer) | {"case_id": self.second})
        self.model.assert_not_called()

    @staticmethod
    def sales():
        return {table.__name__: list(table.objects.order_by("pk").values())
                for table in (Case, CaseEvent, Customer, Offer, Aftercare, Operation)}

    def message(self, text, reading, *, intent="clarify", verification=None, local=False):
        before = self.sales()
        self.model.reset_mock(side_effect=True)
        self.model.return_value = reading
        if verification is not None:
            self.model.side_effect = [reading, verification]
        event = command("message", text=text)
        result = self.send(event)
        self.assertEqual((result["mode"], result["intent"]), ("auto", intent))
        self.assertEqual(self.sales(), before)
        if intent == "clarify":
            self.assertIsNone(result["proposal"])
        if verification is not None:
            record = Audit.objects.get(topic="intent.read", payload__event=event["event_id"])
            self.assertEqual(record.payload["reason"], "disagreement")
        expected = 2 if verification is not None or intent == "change" else 1
        self.assertEqual(self.model.call_count, 0 if local else expected)
        return event, result["proposal"]

    def test_hotel_decrement_keeps_other_fields_without_reusing_a_two_adult_rate(self):
        original = self.send(accept(self.issue(STAY)))["case_id"]
        text = "На одного взрослого меньше, остальное без изменений."
        _, proposal = self.message(text, amount("-1N", text, field="adults"), intent="change")
        self.assertEqual((proposal["case_id"], proposal["fields"]), (original, {"adults": 1}))
        result = self.send(command("confirm_intent", case_id=original, proposal_id=proposal["id"]))
        child = result["aftercare"]["replacement_case_id"]
        self.assertEqual(Case.objects.get(pk=child).fields, STAY | {"adults": 1})
        self.assertEqual(result["replacement"]["reason"], "no_match")
        self.assertNotIn("offer", result["replacement"])
        self.assertFalse(Offer.objects.filter(case_id=child).exists())
        self.assertEqual(Operation.objects.count(), 1)

    def test_class_decrement_is_repriced_once_and_does_not_submit_the_draft(self):
        self.sport(two=True)
        before = self.sales()
        text = "Please take one person off the one-off yoga class. Keep the membership as it is."
        event, proposal = self.message(text, amount("-1N", "take one person off"), intent="change")
        self.assertEqual((proposal["case_id"], proposal["fields"]), (self.first, {"participants": 1}))
        replay = self.send(event)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["proposal"], proposal)
        self.assertEqual(RequestReading.objects.count(), 1)
        self.send(command("confirm_intent", case_id=self.second, proposal_id=proposal["id"]), 409)
        self.assertEqual(self.sales(), before)

        confirmation = command("confirm_intent", case_id=self.first, proposal_id=proposal["id"])
        result = self.send(confirmation)
        draft, offer = result["aftercare"], result["replacement"]["offer"]
        self.assertEqual((draft["case_id"], draft["state"]), (self.first, "draft"))
        child = draft["replacement_case_id"]
        self.assertEqual(Case.objects.get(pk=child).fields, LESSON | {"participants": 1})
        self.assertEqual((offer["calculation"]["quantity"], offer["total"]), (1, "500.00"))
        self.assertFalse(CaseEvent.objects.filter(case_id=child, kind="consent").exists())
        self.assertEqual(list(Operation.objects.order_by("pk").values()), before["Operation"])
        calculated = self.sales()
        self.assertTrue(self.send(confirmation)["duplicate"])
        self.assertEqual(self.sales(), calculated)
        self.assertEqual(self.model.call_count, 2)

    def test_short_selection_uses_the_previous_delta_and_the_selected_cases_own_count(self):
        self.sport(two=True)
        text = "Добавьте ещё 1 участника в одну из заявок."
        self.message(text, read("clarify"))
        _, proposal = self.message("2", amount("+1N", "Добавьте ещё 1 участника", 2), intent="change")
        self.assertEqual((proposal["case_id"], proposal["fields"]), (self.second, {"participants": 4}))

    def test_short_selection_cannot_supply_the_new_count(self):
        self.sport(two=True)
        self.message("Добавьте ещё одного участника в одну из заявок.", read("clarify"))
        self.message("2", amount("2", "2", 2))

    def test_short_selection_cannot_be_redirected_to_another_request(self):
        self.sport(two=True)
        self.message("Please cancel one of our yoga requests.", read("clarify"))
        self.message("2", read("cancel", 1))

    def test_marked_number_must_agree_with_the_target(self):
        self.sport(two=True)
        for text in ("Отмените №2", "Cancel #2", "№2, ещё раз №2", "№1 оставьте, отмените №9"):
            with self.subTest(text=text):
                self.message(text, read("cancel", 1), local="№9" in text)
                self.now.return_value += timedelta(minutes=5)

    def test_target_number_is_not_quantity_evidence(self):
        self.sport(two=True)
        text = "№2, нас будет 4"
        for value, excerpt in (("8", text), ("2", "№2"), ("2", "2")):
            with self.subTest(value=value, excerpt=excerpt):
                self.message(text, amount(value, excerpt, 2))
                self.now.return_value += timedelta(minutes=5)
        _, proposal = self.message(text, amount("4", "нас будет 4", 2), intent="change")
        self.assertEqual((proposal["case_id"], proposal["fields"]), (self.second, {"participants": 4}))

    def test_absolute_value_cannot_be_justified_by_the_difference(self):
        self.sport()
        text = "Нас будет 3"
        self.message(text, amount("5", text))

    def test_cropped_digit_is_not_a_quantity(self):
        self.sport()
        for text in ("12 человек", "Нас будет 1,5", "Будет 1–3 участника"):
            with self.subTest(text=text):
                self.message(text, amount("1", "1"))
                self.now.return_value += timedelta(minutes=5)

    def test_decrement_cannot_leave_zero_participants(self):
        self.sport()
        text = "Уберите 2 участников."
        self.message(text, amount("-2N", text))

    def test_equal_results_do_not_hide_different_quantity_operations(self):
        self.sport()
        text = "Добавьте ещё одного участника, всего нас будет трое."
        self.message(text, amount("+1N", "Добавьте ещё одного участника"),
                     verification=amount("3", "всего нас будет трое"))
