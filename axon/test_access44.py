"""3.1.1–2, 3.2.1–4, 3.3.2. Two guests of one organization each have case #1."""
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import post_intent
from .models import (Aftercare, Case, CaseEvent, Conversation, Customer, Message,
                     Offer, Operation, Outbox, RequestReading, Submission)
from .test_api import Lab, accept, command, post
from .test_changes34 import LESSON, STAY


def snapshot(case_id):
    chat = Case.objects.get(pk=case_id).conversation
    rows = [Conversation.objects.filter(pk=chat.pk), Customer.objects.filter(pk=chat.customer_id)]
    rows.extend(table.objects.filter(conversation=chat)
                for table in (Case, Message, RequestReading, Outbox))
    rows.extend(table.objects.filter(case__conversation=chat)
                for table in (CaseEvent, Offer, Submission, Aftercare, Operation))
    return {query.model.__name__: list(query.order_by("pk").values()) for query in rows}


class ChatAccess(Lab):
    def open(self, code=None):
        super().open(code or self.profile)

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk)))
        self.interpreter = self.enterContext(patch.object(post_intent, "interpret"))
        self.other_guest, self.other_path = self.guest, self.path
        self.other, self.other_offer = self.submit(self.other_fields, "other@example.invalid")
        self.open()
        self.mine, self.offer = self.submit(self.fields, "mine@example.invalid")
        self.assertNotEqual(self.mine, self.other)
        self.assertNotEqual(self.path, self.other_path)
        self.assertEqual(Conversation.objects.filter(tenant=self.org).count(), 2)

    def submit(self, fields, contact):
        offer = self.issue(fields)
        result = self.send(accept(offer) | {"fields": {"contact": contact}})
        self.assertEqual((result["stage"], result["case_number"]), ("requested", 1))
        return result["case_id"], offer["id"]

    def proposal(self, guest, path, case, text, edits):
        # Only interpretation is scripted. IDs and prices come from the web API.
        self.interpreter.return_value = post_intent.Reading("change", "interpreted", target=1, patch=edits)
        response = post(guest, path, command("message", case_id=case, text=text))
        self.assertEqual(response.status_code, 200, response.content)
        proposal = response.json()["proposal"]
        self.assertEqual((proposal["case_id"], proposal["case_number"], proposal["fields"]),
                         (case, 1, edits))
        return proposal["id"]

    def denied(self, response, status):
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(set(response.json()), {"error"})

    def assert_single_draft(self, event, other_before):
        result = self.send(event)
        draft = result["aftercare"]
        self.assertEqual((draft["case_id"], draft["state"]), (self.mine, "draft"))
        child = Case.objects.get(pk=draft["replacement_case_id"])
        self.assertEqual(child.conversation_id, Case.objects.get(pk=self.mine).conversation_id)
        self.assertEqual(child.fields, self.fields | self.edits)
        self.assertEqual(result["replacement"]["offer"]["total"], self.total)
        self.assertFalse(Operation.objects.filter(case=child).exists())
        self.assertEqual(Aftercare.objects.count(), 1)
        self.assertEqual(snapshot(self.other), other_before)
        applied = snapshot(self.mine)
        replay = self.send(event)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["replacement_case_id"], str(child.pk))
        self.assertEqual(snapshot(self.mine), applied)
        self.assertEqual(snapshot(self.other), other_before)

    def test_read_requires_matching_guest_and_chat_local_case(self):
        before = snapshot(self.other)
        self.denied(self.guest.get(self.other_path, {"case_id": self.other}), 403)
        self.denied(self.guest.get(self.path, {"case_id": self.other}), 404)
        detail = self.guest.get(self.path, {"case_id": self.mine}).json()
        self.assertEqual(detail["case_id"], self.mine)
        self.assertEqual(detail["fields"], self.fields | {"contact": "mine@example.invalid"})
        self.assertNotIn("other@example.invalid", str(detail))
        self.assertNotIn(self.other, str(detail))
        self.assertEqual(snapshot(self.other), before)

    def test_confirmation_belongs_to_the_chat_that_received_the_proposal(self):
        other = self.proposal(self.other_guest, self.other_path, self.other, *self.other_edit)
        before = snapshot(self.other)
        mine = self.proposal(self.guest, self.path, self.mine, self.text, self.edits)
        self.assertNotEqual(mine, other)
        pending = snapshot(self.mine)
        confirmation = command("confirm_intent", case_id=self.mine, proposal_id=mine)
        self.denied(post(self.guest, self.path, confirmation | {"proposal_id": other}), 409)
        foreign = command("confirm_intent", case_id=self.other, proposal_id=other)
        self.denied(post(self.guest, self.other_path, foreign), 403)
        self.assertEqual(snapshot(self.mine), pending)
        self.assertEqual(snapshot(self.other), before)
        self.assert_single_draft(confirmation, before)
        self.assertEqual(self.other_guest.get(self.other_path).json()["proposal"]["id"], other)

    def test_marked_unknown_is_local_and_cannot_seed_a_followup(self):
        before = snapshot(self.other)
        responses = []
        for marker in ("№99", "#99", "№1 и №99", "#0099", "№99го", "№1А", "＃99"):
            result = self.send(command("message", text=marker + " " + self.text))
            self.assertEqual(result["mode"], "auto")
            self.assertIsNone(result["proposal"])
            self.assertNotIn("KGS", result["reply"])
            responses.append(result["reply"])
        self.assertEqual(len(set(responses)), 1)
        self.interpreter.assert_not_called()
        self.interpreter.return_value = post_intent.Reading("clarify", "interpreted")
        self.send(command("message", text="А моя?"))
        self.assertIsNone(self.interpreter.call_args.args[0]["previous"])
        self.assertEqual(snapshot(self.other), before)

    @patch("axon.core.edit_values.unknown_marker", return_value=False)
    def test_wrong_number_cannot_fall_back_to_my_only_request(self, bypass):
        before = snapshot(self.other)
        for intent, ref in (("cancel", ""), ("change", ""), ("estimate", ""),
                            ("consult", "total:1"), ("consult", "terms:1")):
            with self.subTest(intent=intent, ref=ref):
                self.interpreter.return_value = post_intent.Reading(
                    intent, "interpreted", target=1, patch=self.edits, reference=ref)
                result = self.send(command("message", text="№99 " + self.text))
                self.assertEqual(result["intent"], "clarify")
                self.assertIsNone(result["proposal"])
                self.assertNotIn("KGS", result["reply"])
                self.assertEqual(result["mode"], "auto")
        self.assertEqual(snapshot(self.other), before)
        self.assertFalse(Aftercare.objects.exists())

    def test_direct_change_requires_the_original_case_and_its_offer(self):
        before = snapshot(self.other)
        pending = snapshot(self.mine)
        change = command("request_change", case_id=self.mine, offer_id=self.offer,
                         expected_revision=0, fields=self.edits)
        foreign = change | {"case_id": self.other, "offer_id": self.other_offer,
                            "fields": self.other_edit[1]}
        self.denied(post(self.guest, self.other_path, foreign), 403)
        self.denied(post(self.guest, self.path, foreign), 404)
        self.denied(post(self.guest, self.path, change | {"offer_id": self.other_offer}), 409)
        self.assertEqual(snapshot(self.mine), pending)
        self.assertEqual(snapshot(self.other), before)
        self.assert_single_draft(change, before)


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class HotelAccess(ChatAccess, TestCase):
    profile = "hotel"
    fields = STAY
    other_fields = dict(STAY, check_in="2027-03-17", check_out="2027-03-20")
    text = "Перенесите выезд на 8 марта"
    edits = {"check_out": "2027-03-08"}
    other_edit = ("Выезд 21 марта", {"check_out": "2027-03-21"})
    total = "15000.00"


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SportAccess(ChatAccess, TestCase):
    profile = "sport"
    fields = LESSON
    other_fields = dict(LESSON, participants=1)
    text = "Приду один"
    edits = {"participants": 1}
    other_edit = ("Нас будет двое", {"participants": 2})
    total = "500.00"
