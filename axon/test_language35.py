"""ТЗ 3.2.1–6. Free text after submission is never consent to a CRM action.

Only the model HTTP response is scripted. These tests exercise the server's
handling of a given reading, not the model's ability to infer it.
"""
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Case, CaseEvent, Customer, Offer, Operation
from .test_api import Lab, accept, command
from .test_changes34 import LESSON, STAY
from .test_model_transport import answer, change, response


DATA = Path(__file__).resolve().parents[1] / "tests" / "fresh35.json"
SCENARIOS = {row["id"]: row for row in json.loads(DATA.read_text(encoding="utf-8"))}
REQUESTS = {
    "hotel": (STAY, STAY | {"check_in": "2027-03-10", "check_out": "2027-03-13"}),
    "sport": (LESSON, dict(kind="membership", service="yoga", participants=3)),
}


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class LanguageAfterSubmission(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": str(self.org.pk), "AXON_AFTERCARE_ORGS": str(self.org.pk),
            "AXON_OPENAI_API_KEY": "synthetic", "AXON_OPENAI_MODEL": "synthetic"}))

    def submit(self, row):
        if row["profile"] == "sport":
            self.open("sport")
        self.cases = {}
        for number, fields in enumerate(REQUESTS[row["profile"]][:row["count"]], 1):
            if number == 1:
                case = self.guest.get(self.path).json()["case_id"]
            else:
                case = self.send(command("new_case"))["case_id"]
            offer = self.send(command("quote", case_id=case, fields=fields))["offer"]
            contact = f"case-{number}@example.invalid"
            event = accept(offer) | {"case_id": case, "fields": {"contact": contact}}
            self.assertEqual(self.send(event)["stage"], "requested")
            self.cases[number] = (case, offer["id"], contact)
        self.model.assert_not_called()

    @staticmethod
    def evidence():
        # A conversation can record a message or a proposal. The actual sales
        # records, contacts, consents and aftercare ledger must stay unchanged.
        return {
            "cases": list(Case.objects.order_by("pk").values("pk", "stage", "fields", "revision")),
            "events": {event["id"]: event for event in CaseEvent.objects.values()},
            **{table.__name__: list(table.objects.order_by("pk").values())
               for table in (Customer, Offer, Operation, Aftercare)},
        }

    def check_handoff(self, before, after):
        # Every case in this chat advances by exactly one event. Leave all
        # pre-existing event rows in the comparison, including their payloads.
        selected = {key for key, _, _ in self.cases.values()}
        expected = {}
        for case in before["cases"]:
            if str(case["pk"]) in selected:
                case["revision"] += 1
                expected[case["pk"]] = case["revision"]
        self.assertEqual(len(expected), len(selected))
        added = after["events"].keys() - before["events"].keys()
        events = [after["events"].pop(key) for key in added]
        self.assertCountEqual([(e["case_id"], e["seq"], e["kind"]) for e in events],
                              [(key, seq, "handoff") for key, seq in expected.items()])
        for key in selected:
            self.assertEqual(self.guest.get(self.path, {"case_id": key}).json()["mode"], "waiting")

    def message(self, row):
        before = self.evidence()
        text, intent, target = row["text"], row["intent"], row["target"]
        changes = [change(key, str(value), text) for key, value in row["fields"].items()]
        # The source contains a shift, not two literal dates. The expected
        # dates in fresh35 remain the independent check on server arithmetic.
        if row["id"] == "hotel_35_shift":
            changes = [change(":period", "+1D", "на сутки позже")]
        self.model.reset_mock()
        self.model.return_value = response(answer(intent, changes, str(target) if target else ""))
        result = self.send(command("message", text=text))
        self.assertEqual(result["intent"], intent)
        self.assertEqual(result["mode"], "waiting" if intent == "staff" else "auto")
        self.assertTrue(result["reply"].strip())
        after = self.evidence()
        if intent == "staff":
            self.check_handoff(before, after)
        self.assertEqual(after, before)
        self.assertTrue(self.model.called)
        for call in self.model.call_args_list:
            request = json.loads(call.args[0])
            packet = json.loads(request["input"])
            self.assertEqual(packet["text"], text)
            self.assertEqual(len(packet["cases"]), len(self.cases))
            for case, offer, contact in self.cases.values():
                for private in (contact, case, offer):
                    self.assertNotIn(private, str(request))
                self.assertNotIn(contact, str(result))
        proposal = result["proposal"]
        if target is None:
            self.assertIsNone(proposal)
            return
        self.assertEqual(self.model.call_count, 2)
        self.assertTrue(proposal["id"])
        self.assertIs(type(proposal["case_number"]), int)
        self.assertEqual((proposal["case_number"], proposal["case_id"], proposal["action"], proposal["fields"]),
                         (target, self.cases[target][0], "request_" + intent, row["fields"]))
        return proposal

    def confirm(self, row, proposal):
        case, offer, _ = self.cases[row["target"]]
        event = command("confirm_intent", case_id=case, proposal_id=proposal["id"])
        result = self.send(event)
        link = result["aftercare"]
        self.assertEqual((link["case_id"], link["offer_id"], link["revision"]), (case, offer, 1))
        self.assertEqual(str(Aftercare.objects.get().case_id), case)
        self.assertEqual(Operation.objects.count(), len(self.cases))
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), len(self.cases))
        self.assertEqual(self.model.call_count, 2)
        return result

    def amendment(self, key, total):
        row = SCENARIOS[key]
        self.submit(row)
        result = self.confirm(row, self.message(row))
        self.assertEqual(result["aftercare"]["state"], "draft")
        child = result["aftercare"]["replacement_case_id"]
        original = REQUESTS[row["profile"]][row["target"] - 1]
        self.assertEqual(Case.objects.get(pk=child).fields, original | row["fields"])
        replacement = result["replacement"]
        self.assertEqual(replacement["case_id"], child)
        self.assertEqual((replacement["offer"]["total"], replacement["offer"]["currency"]), (total, "KGS"))

    def cancellation(self, key):
        row = SCENARIOS[key]
        self.submit(row)
        result = self.confirm(row, self.message(row))
        self.assertEqual(result["aftercare"]["state"], "pending")
        self.assertIsNone(result["aftercare"]["replacement_case_id"])
        self.assertNotIn("replacement", result)

    def no_action(self, key):
        row = SCENARIOS[key]
        self.submit(row)
        self.message(row)

    def test_hotel_moves_both_dates_by_one_day_without_changing_duration(self):
        self.amendment("hotel_35_shift", "10000.00")

    def test_hotel_reprices_only_the_second_stay(self):
        self.amendment("hotel_35_checkout", "20000.00")

    def test_hotel_cancellation_skips_the_negated_target(self):
        self.cancellation("hotel_35_cancel")

    def test_hotel_category_shared_by_two_requests_requires_clarification(self):
        self.no_action("hotel_35_twin")

    def test_hotel_kyrgyz_negation_keeps_the_stay(self):
        self.no_action("hotel_35_keep")

    def test_sport_reprices_membership_without_copying_session(self):
        self.amendment("sport_35_membership", "6000.00")

    def test_sport_kyrgyz_cancellation_selects_class_only(self):
        self.cancellation("sport_35_cancel")

    def test_sport_yoga_alone_cannot_select_class_or_membership(self):
        self.no_action("sport_35_yoga")

    def test_sport_mixed_language_negation_keeps_the_class(self):
        self.no_action("sport_35_keep")

    def test_sport_asking_for_staff_about_cancellation_stops_automation(self):
        self.no_action("sport_35_staff")

    def test_english_ambiguity_then_kyrgyz_selection_in_same_chat(self):
        self.no_action("sport_35_yoga")
        row = SCENARIOS["sport_35_cancel"]
        proposal = self.message(row)
        self.assertEqual(self.confirm(row, proposal)["aftercare"]["state"], "pending")
