"""§§3.1.1–2, 3.2.3, 3.2.6. Contact refusal, queue visibility and ownership."""
from unittest.mock import patch

from django.test import TestCase, TransactionTestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Case, CaseEvent, Message, Operation
from .test_api import BASE, Lab, accept, command
from .test_changes34 import LESSON, STAY
from .test_races33 import ConsentRaces


class QueueLab(Lab):
    def setUp(self):
        super().setUp()
        self.staff, self.manager = self.employee("sales")

    def sales(self):
        return [row["id"] for row in self.staff.get(BASE + "/cases?queue=sales").json()["cases"]]

    def review(self):
        self.assertEqual(self.staff.get(BASE + "/aftercare").status_code, 403)
        return [(row["case_id"], row["state"]) for row in
                self.admin.get(BASE + "/aftercare").json()["requests"]]


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class QueueAccess(QueueLab, TestCase):
    def test_contact_and_staff_in_one_turn_only_offers_a_local_action(self):
        self.issue(STAY)
        with patch.object(openai_provider, "_post") as transport:
            result = self.send(command("message", text="Телефон не дам, позовите менеджера сюда"))
            transport.assert_not_called()
        self.assertEqual(result["available_actions"], ["handoff"])
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(self.sales(), [])
        self.assertFalse(Operation.objects.exists())

    def test_refusal_then_chat_only_handoff_preserves_context_without_submission(self):
        self.open("sport")
        offer = self.issue(LESSON)
        refusal = command("message", text="Телефон оставлять не хочу.")
        with patch.object(openai_provider, "_post") as transport:
            result = self.send(refusal)
            self.assertEqual(result["mode"], "auto")
            self.assertTrue(self.send(refusal)["duplicate"])
            transport.assert_not_called()
        case = result["case_id"]
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], offer["id"])
        self.assertEqual(self.sales(), [])
        self.send(command("handoff", case_id=case))
        row, = self.staff.get(BASE + "/cases?mode=waiting").json()["cases"]
        self.assertEqual((row["id"], row["customer"]), (case, None))
        self.assertEqual(self.staff.get(self.path).status_code, 404)
        self.send(command("take_request", case_id=case), 404, self.staff)
        self.send(command("take", case_id=case), client=self.staff)
        detail = self.staff.get(self.path).json()
        self.assertEqual(detail["contacts"], {})
        self.assertEqual([m["body"] for m in detail["messages"]].count(refusal["text"]), 1)
        self.send(command("reply", text="Отвечу здесь, в чате."), client=self.staff)
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())

    def test_cancel_review_blocks_stale_pickup_until_guest_withdraws(self):
        offer = self.issue(STAY)
        case = self.send(accept(offer))["case_id"]
        self.assertEqual(self.sales(), [case])
        pickup = command("take_request", case_id=case)
        scope = dict(case_id=case, offer_id=offer["id"])
        cancel = command("request_cancel", **scope, expected_revision=0)
        self.send(cancel)
        self.assertEqual(self.sales(), [])
        self.assertEqual(self.review(), [(case, "pending")])
        self.send(pickup, 404, self.staff)
        self.assertEqual(self.staff.get(self.path).status_code, 404)
        self.send(command("withdraw_request", **scope, expected_revision=1))
        self.assertTrue(self.send(cancel)["duplicate"])
        self.assertEqual(self.review(), [])
        self.assertEqual(self.sales(), [case])
        self.send(pickup, client=self.staff)
        self.assertEqual(self.sales(), [])
        self.assertEqual(CaseEvent.objects.filter(kind="take").count(), 1)
        self.assertEqual(str(Operation.objects.get().offer_id), offer["id"])


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class QueueRaces(QueueLab, TransactionTestCase):
    request = ConsentRaces.request
    race = ConsentRaces.race

    def setUp(self):
        super().setUp()
        offer = self.issue(STAY)
        self.case = self.send(accept(offer))["case_id"]
        self.edit = command("request_change", case_id=self.case, offer_id=offer["id"],
                            expected_revision=0, fields={"check_out": "2027-03-08"})
        self.pickup = command("take_request", case_id=self.case)

    def test_employee_pickup_first_keeps_later_messages_with_owner(self):
        self.actor = self.manager  # ConsentRaces.request uses this identity for staff calls.
        self.race(self.request(self.pickup, staff=True), self.request(self.edit), "automation_stopped")
        self.assertFalse(Aftercare.objects.exists())
        self.assertEqual(Case.objects.get().assignee_id, self.manager.pk)
        count = Message.objects.filter(author="assistant").count()
        note = command("message", text="Не звоните, отвечайте только здесь.")
        self.send(note)
        self.assertTrue(self.send(note)["duplicate"])
        detail = self.staff.get(self.path).json()
        self.assertEqual([m["body"] for m in detail["messages"]].count(note["text"]), 1)
        self.assertEqual(Message.objects.filter(author="assistant").count(), count)
        self.assertEqual(Operation.objects.count(), 1)

    def test_change_first_blocks_even_admin_pickup_and_keeps_review_visible(self):
        self.race(self.request(self.edit), self.request(self.pickup, staff=True), "request_not_available")
        self.assertEqual(self.review(), [(self.case, "draft")])
        self.assertEqual(self.sales(), [])
        self.assertFalse(CaseEvent.objects.filter(kind="take").exists())
        self.assertFalse(Case.objects.filter(assignee__isnull=False).exists())
        self.assertEqual(Operation.objects.count(), 1)
