"""3.1.2, 3.2.1, 3.2.3–6. Withdrawing a fact never cancels a submitted request."""
import os
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Audit, CaseEvent, Customer, Offer, Operation
from .test_api import Lab, NOW, RETREAT, STAY, accept, command
from .test_model_transport import answer, change, response


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SalesWithdrawal(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_API_KEY": "synthetic-only",
            "AXON_OPENAI_MODEL": "synthetic"}))

    def withdraw(self, key, text, **scope):
        self.model.return_value = response(answer(changes=[change(key, None, text)]))
        event = command("message", text=text, **scope)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.model.call_count, 2)
        return result

    def grant(self, enabled):
        self.send(command("grant", enabled=enabled, entitlement="retreat-2027",
                          reason="Учебный список"), client=self.admin)

    def test_withdrawn_category_blocks_cheapest_offer_even_through_form(self):
        self.grant(True)
        original = self.send(command("quote", fields=RETREAT | {"category": "Twin"},
                                     rate_id="rate-a"))["offer"]
        self.assertEqual(original["total"], "10000.00")
        result = self.withdraw("category", "Уберите прежнюю категорию номера")
        self.assertEqual((result["stage"], result["missing"]), ("intake", ["category"]))
        self.assertIn("Категория", result["reply"])
        self.assertEqual(result["reply"].count("?"), 1)
        detail = self.guest.get(self.path).json()
        self.assertEqual((detail["fields"], detail["offer"]), (RETREAT, None))
        self.assertEqual(self.send(command("quote"))["missing"], ["category"])
        self.send(accept(original), 409)
        self.assertEqual(self.send(command("quote", fields={"category": "Twin"}))["reason"], "no_match")
        self.assertEqual(Offer.objects.count(), 1)
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(self.admin.get(self.path).json()["entitlements"], ["retreat-2027"])
        replacement = self.send(command("quote", rate_id="retreat-pass"))["offer"]
        self.assertEqual(replacement["total"], "8000.00")
        self.assertNotEqual(replacement["id"], original["id"])

    def test_losing_discount_during_clarification_cannot_select_regular_rate(self):
        self.grant(True)
        old = self.issue(RETREAT)
        self.assertEqual(old["rate_id"], "retreat-pass")
        result = self.withdraw("check_out", "Снимите прежнюю дату выезда")
        self.assertEqual(result["missing"], ["check_out"])
        self.assertEqual(CaseEvent.objects.filter(kind="fields").latest("seq").payload, {"check_out": None})
        self.grant(False)
        retry = self.send(command("quote", fields={"check_out": RETREAT["check_out"]}))
        self.assertEqual((retry["stage"], retry["reason"]), ("intake", "no_match"))
        self.assertEqual(Offer.objects.count(), 1)
        self.send(accept(old), 409)
        self.assertEqual(self.send(command("quote", rate_id="rate-a"))["offer"]["total"], "10000.00")

    def test_new_discount_does_not_replace_previous_regular_rate(self):
        old = self.send(command("quote", fields=RETREAT, rate_id="rate-a"))["offer"]
        result = self.withdraw("rooms", "Уберите количество номеров")
        self.assertEqual(result["missing"], ["rooms"])
        self.grant(True)
        fresh = self.issue({"rooms": 1})
        self.assertEqual((fresh["rate_id"], fresh["total"]), ("rate-a", "10000.00"))
        self.assertNotEqual(fresh["id"], old["id"])
        self.send(accept(old), 409)

    def test_withdrawal_does_not_renew_rate_selection(self):
        self.issue(STAY)
        self.now.return_value = NOW + timedelta(minutes=14)
        self.withdraw("rooms", "Уберите количество номеров")
        self.now.return_value = NOW + timedelta(minutes=15)
        result = self.send(command("quote", fields={"rooms": 1}))
        self.assertEqual(result["reason"], "no_match")
        self.assertEqual(Offer.objects.count(), 1)

    def test_total_reopens_composition_only_in_the_selected_stay(self):
        first = self.send(command("quote", fields=STAY | {"guest_count": 2}))["case_id"]
        second = self.send(command("new_case"))["case_id"]
        other = self.send(command("quote", case_id=second, fields=RETREAT))["offer"]
        result = self.withdraw("guest_count", "Уберите общее число гостей", case_id=first)
        self.assertCountEqual(result["missing"], ["adults", "children_ages"])
        details = self.guest.get(self.path, {"case_id": first}).json()
        self.assertEqual(details["fields"], {k: STAY[k] for k in ("check_in", "check_out", "rooms")})
        self.assertIsNone(details["offer"])
        self.assertEqual(self.guest.get(self.path, {"case_id": second}).json()["offer"], other)

    def test_protected_list_withdrawal_requires_review(self):
        self.send(command("quote", fields={"children_ages": "4,9"}))
        result = self.withdraw("children_ages", "Уберите указанные возрасты детей")
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"children_ages": "4,9"})
        self.assertTrue(Audit.objects.filter(payload__handoff_reason="profile_review").exists())

    def test_withdrawn_sport_service_releases_session_and_needs_fresh_choice(self):
        self.open("sport")
        old = self.issue({"service": "yoga", "kind": "class", "session_id": "slot-1", "participants": 2})
        result = self.withdraw("service", "Уберите выбранную услугу")
        self.assertEqual(result["stage"], "intake")
        self.assertIn("service", result["missing"])
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"kind": "class", "participants": 2})
        self.send(accept(old), 409)
        resumed = self.send(command("quote", fields={"service": "yoga"}))
        self.assertEqual(resumed["missing"], ["session_id"])
        self.assertEqual(self.send(command("quote", fields={"session_id": "slot-1"}))["reason"], "no_match")
        self.assertEqual(self.send(command("quote", rate_id="yoga-class"))["offer"]["total"], "1000.00")

    def test_submitted_request_cannot_be_rewritten_or_cancelled_by_text(self):
        offer = self.issue(STAY)
        self.send(accept(offer))
        before = self.guest.get(self.path).json()["fields"]
        contacts = Customer.objects.get().contacts
        result = self.send(command("message", text="Уберите прежнюю дату заезда"))
        self.model.assert_not_called()
        self.assertEqual((result["stage"], result["mode"]), ("requested", "waiting"))
        self.assertEqual(self.guest.get(self.path).json()["fields"], before)
        self.assertEqual(Customer.objects.get().contacts, contacts)
        operation = Operation.objects.get()
        self.assertEqual((str(operation.offer_id), operation.state), (offer["id"], "succeeded"))
