"""3.2.1–5. Relative changes to submitted cases, consent and failed readings."""
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Audit, Case, CaseEvent, Message, Offer, Operation, RequestReading
from .test_api import Lab, accept, command
from .test_changes34 import LESSON, STAY
from .test_guard35 import read
from .test_model_transport import change


def shift(text, delta="+1D", target=1, field=":period"):
    return read("change", target, [change(field, delta, text)])


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class SubmittedDateShifts(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.first = self.send(accept(self.issue(STAY)))["case_id"]
        self.model.assert_not_called()

    def second_stay(self):
        case = self.send(command("new_case"))["case_id"]
        fields = dict(STAY, check_in="2027-03-17", check_out="2027-03-20")
        offer = self.send(command("quote", case_id=case, fields=fields))["offer"]
        self.send(accept(offer) | {"case_id": case})
        return case

    @staticmethod
    def sales():
        return {table.__name__: list(table.objects.order_by("pk").values())
                for table in (Case, CaseEvent, Offer, Aftercare, Operation)}

    def allowed_fields(self):
        schema = json.loads(self.model.call_args.args[0])["text"]["format"]["schema"]
        return schema["properties"]["changes"]["items"]["properties"]["field"]["enum"]

    def audit(self, event):
        payload = Audit.objects.get(topic="intent.read", payload__event=event["event_id"]).payload
        for marker in (event["text"], "lab@example.invalid", "private-model-output", ":period",
                       "+1D", "-1W", "2027-03-"):
            self.assertNotIn(marker, str(payload))
        for check in payload["checks"]:
            self.assertEqual(set(check), {"phase", "code"})
            self.assertIn(check["phase"], ("primary", "verification"))
            self.assertRegex(check["code"], r"^[a-z][a-z0-9_]*$")
        return payload

    def test_selected_second_period_uses_its_own_dates_and_replay_is_idempotent(self):
        second = self.second_stay()
        before = self.sales()
        event = command("message", case_id=second, text="Перенесите всю поездку на неделю раньше")
        self.model.return_value = shift(event["text"], "-1W", 2)
        preview = self.send(event)["proposal"]
        self.assertIn(":period", self.allowed_fields())
        expected = {"check_in": "2027-03-10", "check_out": "2027-03-13"}
        self.assertEqual((preview["case_id"], preview["case_number"], preview["fields"]),
                         (second, 2, expected))
        replay = self.send(event)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["proposal"], preview)
        payload = self.audit(event)
        self.assertEqual(payload["calls"], 2)
        self.assertIn({"phase": "verification", "code": "period_shift"}, payload["checks"])
        self.assertEqual(RequestReading.objects.count(), 1)
        self.send(command("confirm_intent", case_id=self.first, proposal_id=preview["id"]), 409)
        self.assertEqual(self.sales(), before)

        confirmation = command("confirm_intent", case_id=second, proposal_id=preview["id"])
        result = self.send(confirmation)
        draft = result["aftercare"]
        self.assertEqual((draft["case_id"], draft["state"]), (second, "draft"))
        child = draft["replacement_case_id"]
        self.assertEqual(Case.objects.get(pk=child).fields, STAY | expected)
        self.assertEqual(result["replacement"]["offer"]["total"], "15000.00")
        self.assertFalse(Operation.objects.filter(case_id=child).exists())
        self.assertFalse(CaseEvent.objects.filter(case_id=child, kind="consent").exists())
        calculated = self.sales()
        self.assertTrue(self.send(confirmation)["duplicate"])
        self.assertEqual(self.sales(), calculated)
        self.assertEqual(self.model.call_count, 2)

    def test_only_departure_changes_and_longer_stay_is_repriced_after_confirmation(self):
        before = self.sales()
        event = command("message", text="Продлите поездку на одну ночь")
        self.model.return_value = shift(event["text"], field="check_out")
        preview = self.send(event)["proposal"]
        self.assertEqual(preview["fields"], {"check_out": "2027-03-08"})
        self.assertEqual(self.sales(), before)
        result = self.send(command("confirm_intent", case_id=self.first, proposal_id=preview["id"]))
        offer = result["replacement"]["offer"]
        self.assertEqual(offer["calculation"]["check_in"], STAY["check_in"])
        self.assertEqual(offer["total"], "15000.00")
        self.assertEqual(Operation.objects.count(), 1)

    def disagreement(self, code, **other):
        before = self.sales()
        event = command("message", text="Перенесите поездку на день позже")
        self.model.side_effect = [shift(event["text"]), shift(event["text"], **other)]
        result = self.send(event)
        self.assertEqual((result["mode"], result["intent"], result["proposal"]),
                         ("auto", "clarify", None))
        payload = self.audit(event)
        self.assertEqual(payload["reason"], "disagreement")
        self.assertIn({"phase": "verification", "code": code}, payload["checks"])
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(self.sales(), before)

    def test_different_targets_do_not_produce_a_proposal(self):
        self.second_stay()
        self.disagreement("target_mismatch", target=2)

    def test_different_deltas_do_not_produce_a_proposal(self):
        self.disagreement("value_mismatch", delta="+2D")

    def test_period_is_unavailable_for_a_sport_session(self):
        self.open("sport")
        self.send(accept(self.issue(LESSON)))
        before = self.sales()
        event = command("message", text="Перенесите занятие на день позже")
        self.model.return_value = shift(event["text"])
        result = self.send(event)
        self.assertEqual((result["mode"], result["intent"], result["proposal"]),
                         ("auto", "clarify", None))
        self.assertEqual(self.audit(event)["checks"], [{"phase": "primary", "code": "invalid_shift"}])
        self.model.assert_called_once()
        self.assertNotIn(":period", self.allowed_fields())
        self.assertEqual(self.sales(), before)

    def exhausted(self, event, responses, phase):
        self.model.side_effect = responses
        result = self.send(event)
        self.assertEqual((result["mode"], result["intent"], result["proposal"]),
                         ("waiting", "staff", None))
        payload = self.audit(event)
        self.assertEqual((payload["reason"], payload["calls"]), ("validation_exhausted", 3))
        errors = [check["phase"] for check in payload["checks"] if check["code"] == "invalid_format"]
        self.assertEqual(errors, [phase] * (3 if phase == "primary" else 2))
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload["reason"], "validation_exhausted")
        self.assertEqual(Operation.objects.count(), 1)
        self.assertFalse(Aftercare.objects.exists())

    def test_three_invalid_primary_readings_stop_automation_in_queue_and_after_takeover(self):
        event = command("message", text="Перенесите поездку на день позже")
        self.exhausted(event, [read("change", 1)] * 3, "primary")
        self.model.reset_mock(side_effect=True)
        replies = Message.objects.filter(author="assistant").count()
        for mode, text in (("waiting", "Или на два дня"), ("human", "Перенесите на неделю")):
            if mode == "human":
                self.send(command("take", case_id=self.first), client=self.admin)
            result = self.send(command("message", case_id=self.first, text=text))
            self.assertEqual(result["mode"], mode)
            self.assertNotIn("reply", result)
            self.assertTrue(Message.objects.filter(author="client", body=text).exists())
        self.model.assert_not_called()
        self.assertEqual(Message.objects.filter(author="assistant").count(), replies)
        self.assertEqual(RequestReading.objects.count(), 1)
        self.assertFalse(Aftercare.objects.exists())

    def test_two_invalid_verifications_cannot_promote_a_single_valid_reading(self):
        event = command("message", text="Перенесите поездку на день позже")
        # Missing evidence is a schema violation. The rejected value must not reach the audit.
        bad = read("change", 1, [{"field": ":period", "value": "private-model-output"}])
        self.exhausted(event, [shift(event["text"]), read("change", 1), bad], "verification")
