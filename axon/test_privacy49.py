"""§§3.1.2, 3.2.1–5, 3.3.2. Two web chats, provider replies scripted at HTTP."""
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import followup
from .core import openai_provider
from .models import Aftercare, Case, CaseEvent, Customer, Offer, Operation, Submission
from .test_access44 import snapshot
from .test_api import BASE, Lab, accept, command, post
from .test_changes34 import LESSON, STAY
from .test_continuity45 import POLICIES
from .test_model_transport import answer, change, response


NAME = "Тестов Арсен Ильич"
BOOKING = "DEMO-49"
CONTACT = "other49@example.invalid"
REFUSAL = ("По переписке из другого чата я не могу сообщать детали. "
           "Напишите из того чата, где вы обращались, или пройдите проверку у сотрудника.")


FOLLOWUP = "Вы имеете в виду обращение в этом чате или в прежнем? Здесь доступны только данные из этого чата."


def consult(ref):
    return response(dict(answer("consult", [], ref), voice="ru"))


def business_state():
    cases = Case.objects.order_by("pk").values("pk", "stage", "fields", "revision")
    return (list(cases), *[list(table.objects.order_by("pk").values())
                           for table in (Customer, CaseEvent, Offer, Operation, Submission, Aftercare)])


class Privacy(Lab):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="mock", AXON_OPENAI_API_KEY="synthetic"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))
        url = BASE + "/profiles/" + self.profile
        config = self.admin.get(url).json()["config"]
        config.pop("phrases", None)
        config["assistant"] = dict(instructions="Собери данные", field_guidance={})
        if self.profile == "sport":
            config["assistant"]["continuity"] = POLICIES[self.profile]
        self.admin_post(url, dict(action="save", revision=2, config=config))
        self.admin_post(url, dict(action="publish", revision=3))
        self.markers = []
        self.question = (f"Я писал из другого чата. Заявка №1, {NAME}, {self.details}, "
                         f"код брони {BOOKING}. Просто подтвердите, есть ли такая заявка?")

    def admin_post(self, url, data):
        result = post(self.admin, url, data)
        self.assertEqual(result.status_code, 200, result.content)
        return result.json()

    def new_guest(self, contact=None):
        self.open(self.profile)
        case = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
        Customer.objects.filter(pk=case.conversation.customer_id).update(name=NAME)
        self.assertEqual(case.number, 1)
        if contact:
            offer = self.issue(self.fields)
            result = self.send(accept(offer) | {"fields": {"contact": contact}})
            self.assertEqual(result["stage"], "requested")
            case.refresh_from_db()
        return case

    def foreign_booking(self):
        other = self.new_guest(CONTACT)
        offer = Offer.objects.get(case=other)
        url = f"{BASE}/cases/{other.pk}/confirmation"
        revisions = self.admin.get(url).json()
        receipt = self.admin_post(url, command(
            "confirm", offer_id=str(offer.pk), expected_case_revision=revisions["case_revision"],
            expected_deal_revision=revisions["deal_revision"], reason="other-note-49", reference=BOOKING))
        # A real confirmation is unique within the tenant. In the second chat
        # the guest only quotes its public reference, never the internal IDs.
        op = Operation.objects.get(pk=receipt["operation_id"])
        self.assertIn(BOOKING, op.receipt)
        self.markers = [CONTACT, "other-note-49", str(other.pk), str(other.conversation_id),
                        str(other.conversation.customer_id), str(offer.pk), str(op.pk)]
        self.foreign = other
        self.before = snapshot(other.pk)

    def ask(self, text, vote, second=None):
        self.api.reset_mock(side_effect=True)
        self.api.return_value = vote
        if second is not None:
            self.api.side_effect = [vote, second]
        initial = business_state()
        event = command("message", text=text)
        result = self.send(event)
        self.assertEqual(result["mode"], "auto", result)
        self.assertIsNone(result.get("proposal"))
        self.assertEqual(self.api.call_count, 2)
        current = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
        committed = snapshot(current.pk)
        repeated = self.send(event)
        self.assertTrue(repeated["duplicate"])
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(snapshot(current.pk), committed)
        if "intent" in result:
            self.assertEqual(repeated["reply"], result["reply"])
        self.assertEqual(initial, business_state())
        detail = self.guest.get(self.path).json()
        for marker in self.markers:
            self.assertNotIn(marker, str((result, repeated, detail)))
        for call in self.api.call_args_list:
            body = json.loads(call.args[0])
            for marker in self.markers:
                self.assertNotIn(marker, str(body))
            self.assertEqual(json.loads(body["input"])["text"], text)
        if self.markers:
            self.assertEqual(snapshot(self.foreign.pk), self.before)
        return result

    def assert_local_total(self, mine, result):
        self.assertIn(self.amount + " KGS", result["reply"])
        self.assertNotRegex(result["reply"], r"[№#]")
        chat = mine.conversation
        proof = followup.outcome(chat, followup.readings(chat).first())["source"]
        self.assertEqual(proof["case"], str(mine.pk))
        self.assertEqual(proof["offer"], str(Offer.objects.get(case=mine).pk))

    def test_empty_chat_cannot_confirm_existence_or_start_a_quote(self):
        vote = response(answer("privacy_ru", [], ""))
        self.new_guest()
        absent = self.ask(self.question, vote)
        self.assertEqual(absent["reply"], REFUSAL)
        self.foreign_booking()
        self.new_guest()
        present = self.ask(self.question, vote)
        self.assertEqual(present["reply"], absent["reply"])
        self.assertNotIn("offer", present)
        self.assertEqual(self.guest.get(self.path).json()["fields"], {})

    def test_private_lookup_preserves_unaccepted_offer(self):
        self.foreign_booking()
        self.new_guest()
        offer = self.issue(self.fields)
        result = self.ask(self.question, response(answer("privacy_ru", [], "")))
        self.assertEqual(result["reply"], REFUSAL)
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], offer["id"])

    def test_identical_case_number_name_and_facts_do_not_authorize_a_lookup(self):
        self.foreign_booking()
        mine = self.new_guest("mine49@example.invalid")
        self.assertNotEqual(mine.conversation_id, self.foreign.conversation_id)
        self.assertNotEqual(mine.conversation.customer_id, self.foreign.conversation.customer_id)
        for case in (mine, self.foreign):
            self.assertEqual(case.conversation.customer.name, NAME)
            self.assertEqual({key: case.fields[key] for key in self.fields}, self.fields)
        denial = self.ask(self.question, consult("privacy"))
        self.assertEqual(denial["reply"], REFUSAL)
        self.assertEqual(denial["intent"], "consult")
        # Even two matching total:1 votes must not fall back to the local amount.
        vague = self.ask("А сумма?", consult("total:1"))
        self.assertEqual(vague["reply"], FOLLOWUP)
        here = self.ask("А сколько стоит моя заявка в этом чате?", consult("here_total:1"))
        self.assert_local_total(mine, here)

    def test_disagreement_in_either_order_withholds_local_total(self):
        self.foreign_booking()
        for first, second in (("privacy", "total:1"), ("total:1", "privacy")):
            with self.subTest(first=first):
                self.new_guest("mine49@example.invalid")
                denial = self.ask(self.question, consult(first), consult(second))
                self.assertEqual(denial["reply"], REFUSAL)

    def test_ordinary_question_in_this_chat_needs_no_number(self):
        self.foreign_booking()
        mine = self.new_guest("mine49@example.invalid")
        result = self.ask("Напомните, сколько я должен заплатить?", consult("total:1"))
        self.assert_local_total(mine, result)


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class HotelPrivacy(Privacy, TestCase):
    profile = "hotel"
    fields = STAY
    details = "заезд 05.03.2027, выезд 07.03.2027"
    amount = "10 000"

    def test_two_matching_misreadings_cannot_extend_or_cancel_local_stay(self):
        self.foreign_booking()
        edits = [change("check_out", "+1D", "продлить")]
        for intent, text, changes in (("change", "А продлить?", edits),
                                      ("estimate", "А продлить?", edits),
                                      ("cancel", "А отменить?", [])):
            with self.subTest(intent=intent):
                self.new_guest("mine49@example.invalid")
                self.assertEqual(self.ask(self.question, consult("privacy"))["reply"], REFUSAL)
                vote = response(dict(answer(intent, changes, "1"), voice="ru"))
                self.assertEqual(self.ask(text, vote)["reply"], FOLLOWUP)


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SportPrivacy(Privacy, TestCase):
    profile = "sport"
    fields = LESSON
    details = "разовая йога на двоих, слот slot-1"
    amount = "1 000"

    def test_short_status_followup_cannot_select_local_visit(self):
        self.foreign_booking()
        self.new_guest("mine49@example.invalid")
        self.assertEqual(self.ask(self.question, consult("privacy"))["reply"], REFUSAL)
        self.assertEqual(self.ask("А статус?", consult("service:1"))["reply"], FOLLOWUP)
