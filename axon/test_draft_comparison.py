"""3.2.3–4. A draft price belongs to one live branch of a submitted request."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import aftercare_state
from .draft_comparison import pair
from .models import Case, Conversation, Offer, Operation
from .test_api import HOTEL, RETREAT, Lab, accept, command
from .test_changes34 import LESSON, STAY


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DraftComparisonTests(Lab, TestCase):
    def submit(self, fields=STAY):
        self.old = self.issue(fields)
        submitted = self.send(accept(self.old))
        self.chat = Conversation.objects.select_for_update().get(pk=submitted["id"])
        self.parent = self.chat.cases.get(pk=submitted["case_id"])

    def change(self, revision=0, **fields):
        result = self.send(command("request_change", case_id=str(self.parent.pk), offer_id=self.old["id"],
                                   fields=fields, expected_revision=revision))
        return result["replacement"]

    def assertCurrent(self, result):
        child, offer = pair(self.chat, self.parent)
        self.assertEqual(str(child.pk), result["case_id"])
        self.assertEqual(str(offer.pk), result["offer"]["id"])
        self.assertEqual(offer.case_id, child.pk)
        self.assertEqual(str(offer.total), result["offer"]["total"])

    def test_only_the_draft_must_be_in_its_live_window(self):
        self.submit()
        self.now.return_value += timedelta(hours=1)
        draft = self.change(check_out="2027-03-08")
        self.assertCurrent(draft)
        self.now.return_value += timedelta(minutes=5)
        self.assertIsNone(pair(self.chat, self.parent))
        self.assertEqual((Offer.objects.count(), Operation.objects.count()), (2, 1))

    def test_parent_cannot_show_unreviewed_child_price(self):
        self.submit()
        draft = self.change(check_out="2027-03-08")
        self.assertCurrent(draft)
        child = Case.objects.get(pk=draft["case_id"])
        child.focus["unread_offer"] = draft["offer"]["id"]
        child.save(update_fields=["focus"])
        self.assertIsNone(pair(self.chat, self.parent))
        refreshed = self.send(command("quote", case_id=draft["case_id"]))
        self.assertCurrent(refreshed)
        self.assertNotEqual(refreshed["offer"]["id"], draft["offer"]["id"])

    def test_republication_requires_a_new_offer_even_with_the_same_prices(self):
        self.submit()
        draft = self.change(check_out="2027-03-08")
        self.configure(self.admin.get(HOTEL).json()["config"])
        self.assertIsNone(pair(self.chat, self.parent))
        updated = self.send(command("quote", case_id=draft["case_id"]))
        self.assertEqual(updated["offer"]["total"], draft["offer"]["total"])
        self.assertNotEqual(updated["offer"]["id"], draft["offer"]["id"])
        self.assertCurrent(updated)

    def test_revoked_discount_cannot_be_reused(self):
        self.submit(RETREAT)
        grant = dict(case_id=str(self.parent.pk), entitlement="retreat-2027", reason="Учебная проверка")
        self.send(command("grant", **grant, enabled=True), client=self.admin)
        result = self.send(command("request_change", case_id=str(self.parent.pk), offer_id=self.old["id"],
                                   fields={}, rate_id="retreat-pass", expected_revision=0))
        self.assertCurrent(result["replacement"])
        self.send(command("grant", **grant, enabled=False), client=self.admin)
        self.assertIsNone(pair(self.chat, self.parent))

    def test_sport_ignores_incomplete_draft_and_stops_after_consent(self):
        self.open("sport")
        self.submit(dict(service="yoga", kind="membership", participants=2))
        draft = self.change(kind="class")
        self.assertIsNone(pair(self.chat, self.parent))
        fresh = self.send(command("quote", case_id=draft["case_id"],
                                  fields={"session_id": LESSON["session_id"]}))
        self.assertCurrent(fresh)
        self.send(accept(fresh["offer"]) | {"case_id": draft["case_id"]})
        self.assertIsNone(pair(self.chat, self.parent))

    def test_withdrawal_never_revives_the_old_branch(self):
        self.submit()
        old = self.change(check_out="2027-03-08")
        self.send(command("withdraw_request", case_id=str(self.parent.pk), offer_id=self.old["id"],
                          expected_revision=1))
        self.assertIsNone(pair(self.chat, self.parent))
        new = self.change(revision=2, check_out="2027-03-09")
        self.assertNotEqual(old["case_id"], new["case_id"])
        self.assertCurrent(new)

    def test_neither_an_independent_quote_nor_another_chat_is_a_pair(self):
        self.submit()
        other = self.send(command("new_case"))["case_id"]
        self.send(command("quote", case_id=other, fields=STAY))
        self.assertIsNone(pair(self.chat, self.parent))
        draft = self.change(check_out="2027-03-08")
        self.assertCurrent(draft)
        self.open()
        foreign = Conversation.objects.exclude(pk=self.chat.pk).get()
        self.assertIsNone(pair(foreign, self.parent))

    def test_mismatched_consent_or_draft_projection_fails_closed(self):
        self.submit()
        draft = self.change(check_out="2027-03-08")
        link = aftercare_state.last(self.parent)
        link.evidence = {}
        with patch.object(aftercare_state, "last", return_value=link):
            self.assertIsNone(pair(self.chat, self.parent))
        Case.objects.filter(pk=draft["case_id"]).update(fields=STAY)
        self.assertIsNone(pair(self.chat, self.parent))
