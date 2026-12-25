"""§§3.1.1–2, 3.2.3. A sales pickup must not strand a sibling's change draft."""
from django.test import TestCase, override_settings

from .models import CaseEvent
from .test_api import BASE, Lab, accept, command
from .test_changes34 import LESSON, STAY


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SalesDraftScope(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.staff, _ = self.employee("sales")

    def queued(self):
        return {r["id"] for r in self.staff.get(BASE + "/cases?queue=sales").json()["cases"]}

    def pair(self, fields=STAY):
        first = self.guest.get(self.path).json()["case_id"]
        original = self.issue(fields)
        self.send(accept(original))
        second = self.send(command("new_case"))["case_id"]
        other = self.send(command("quote", case_id=second, fields=fields))["offer"]
        self.send(accept(other) | {"case_id": second})
        self.assertTrue({first, second} <= self.queued())
        return first, original, second, other

    def change(self, case, offer, **fields):
        result = self.send(command("request_change", case_id=case, offer_id=offer["id"],
                                   expected_revision=0, fields=fields))
        self.assertEqual(result["aftercare"]["state"], "draft")
        return result["replacement"]

    def withdraw(self, case, offer):
        result = self.send(command("withdraw_request", case_id=case, offer_id=offer["id"],
                                   expected_revision=1))
        self.assertEqual(result["aftercare"]["state"], "withdrawn")

    def test_stale_pickup_cannot_interrupt_draft_and_other_chat_stays_visible(self):
        elsewhere = self.guest.get(self.path).json()["case_id"]
        self.send(accept(self.issue(STAY)))
        self.open()
        first, original, second, _ = self.pair()
        pickup = command("take_request", case_id=second)
        draft = self.change(first, original, check_out="2027-03-08")
        self.assertEqual(self.queued(), {elsewhere})
        self.send(pickup, 404, self.staff)
        self.send(command("take_request", case_id=second), 409, self.admin)
        self.assertFalse(CaseEvent.objects.filter(kind="take").exists())
        self.assertEqual(self.guest.get(self.path, {"case_id": draft["case_id"]}).json()["offer"],
                         draft["offer"])
        self.withdraw(first, original)
        self.assertEqual(self.queued(), {elsewhere, first, second})
        self.assertEqual(self.send(pickup, client=self.staff)["mode"], "human")
        self.assertEqual(self.queued(), {elsewhere})

    def test_each_draft_has_its_own_revision_sequence(self):
        first, original, second, other = self.pair()
        self.change(first, original, check_out="2027-03-08")
        self.change(second, other, check_out="2027-03-09")
        self.withdraw(first, original)
        self.assertEqual(self.queued(), set())
        self.withdraw(second, other)
        self.assertEqual(self.queued(), {first, second})

    def test_sport_consent_releases_only_the_unrelated_sale(self):
        self.open("sport")
        first, original, second, _ = self.pair(LESSON)
        draft = self.change(first, original, participants=3)
        self.assertEqual(self.queued(), set())
        self.send(command("take_request", case_id=second), 404, self.staff)
        self.send(accept(draft["offer"]) | {"case_id": draft["case_id"]})
        self.assertEqual(self.queued(), {second})

    def test_explicit_handoff_still_works_while_a_draft_exists(self):
        first, original, second, _ = self.pair()
        self.change(first, original, check_out="2027-03-08")
        self.assertEqual(self.send(command("handoff", case_id=second))["mode"], "waiting")
        taken = self.send(command("take", case_id=second), client=self.staff)
        self.assertEqual(taken["mode"], "human")
