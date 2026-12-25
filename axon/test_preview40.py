"""3.2.3–6. A hypothetical change must have a verified price and no writes."""
from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from .extensions import sales
from .extensions.preview40 import estimate
from .models import Case, Conversation, Offer
from .test_api import HOTEL, NOW, RETREAT, STAY as PACKAGE, Lab, accept, command
from .test_changes34 import LESSON, STAY


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Preview(Lab, TestCase):
    def submit(self, fields, **choices):
        self.original = self.send(command("quote", fields=fields, **choices))["offer"]
        result = self.send(accept(self.original))
        self.chat = Conversation.objects.select_for_update().get(pk=result["id"])
        self.case = Case.objects.select_for_update().get(pk=result["case_id"])

    def preview(self, **fields):
        before = deepcopy((self.case.fields, self.case.focus, fields))
        with CaptureQueriesContext(connection) as queries:
            result = estimate(self.chat, self.case, fields)
        for entry in queries:
            self.assertTrue(entry["sql"].startswith("SELECT "), entry["sql"])
        self.assertEqual((self.case.fields, self.case.focus, fields), before)
        if result:
            self.assertEqual(result["case"], str(self.case.pk))
            self.assertEqual(result["offer"], self.original["id"])
            self.assertEqual(result["source"], "fixture")
            self.assertIs(result["simulation"], True)
            self.assertEqual(result["currency"], "KGS")
            self.assertNotIn("contact", str(result))
            self.assertNotIn("lab@example.invalid", str(result))
        return result

    def test_hotel_matches_separately_requested_replacement(self):
        self.submit(STAY)
        change = dict(check_out="2027-03-08")
        result = self.preview(**change)
        self.assertEqual(result["total"], "15000.00")
        self.assertEqual(result["calculation"]["nights"], 3)
        self.assertEqual(result["digest"], self.chat.version.digest)
        fresh = self.send(command("request_change", case_id=str(self.case.pk), fields=change,
                                  offer_id=self.original["id"], expected_revision=0))["replacement"]["offer"]
        for key in ("total", "currency", "rate_id", "calculation"):
            self.assertEqual(result[key], fresh[key])
        self.assertIsNone(self.preview(check_out="2027-03-09"))

    def test_republication_reprices_only_the_hypothesis(self):
        self.submit(STAY)
        config = self.admin.get(HOTEL).json()["config"]
        config["catalog"]["rate-a"]["nightly"] = "5100.00"
        self.configure(config)
        self.now.return_value = NOW + timedelta(hours=1)
        result = self.preview(check_out="2027-03-08")
        self.assertEqual(result["total"], "15300.00")
        original = Offer.objects.get()
        self.assertEqual(str(original.total), "10000.00")
        self.assertNotEqual(result["version"], original.evidence["version"])
        self.assertNotEqual(result["digest"], original.evidence["digest"])

    def test_incomplete_invalid_unavailable_and_private_inputs(self):
        self.submit(STAY)
        for change in ({}, dict(check_in="2027-03-08"), dict(check_out="2027-03-07"),
                       dict(check_out="2027-03-16"), dict(check_out="2027-02-30"), dict(rooms=True),
                       dict(guest_count=3), dict(adults=3), dict(category=None), dict(discount=100),
                       dict(check_out="2027-03-08", contact="hidden"), dict(rate_id="rate-a")):
            with self.subTest(change=change):
                self.assertIsNone(self.preview(**change))
        with override_settings(AXON_FIXTURES=False):
            self.assertIsNone(self.preview(check_out="2027-03-08"))
        with patch.object(sales, "options", return_value=({"rate-a": {"total": "0.01"}}, "ok")):
            self.assertIsNone(self.preview(check_out="2027-03-08"))

    def test_different_conversation_or_invalid_projection(self):
        self.submit(STAY)
        self.open()
        other = Conversation.objects.get(pk=self.path.rsplit("/", 1)[1])
        self.assertIsNone(estimate(other, self.case, dict(check_out="2027-03-08")))
        self.case.fields["check_in"] = "2027-03-04"
        self.assertIsNone(self.preview(check_out="2027-03-08"))

    def test_offer_without_proof_of_submission_is_not_an_estimate_source(self):
        self.original = self.issue(STAY)
        self.chat = Conversation.objects.select_for_update().get()
        self.case = Case.objects.select_for_update().get()
        self.assertIsNone(self.preview(check_out="2027-03-08"))
        self.case.stage = "requested"
        self.assertIsNone(self.preview(check_out="2027-03-08"))

    def test_legacy_choice_cannot_authorize_a_fallback(self):
        create = Offer.objects.create

        def legacy(**kwargs):
            kwargs["evidence"].pop("selection")
            return create(**kwargs)

        with patch.object(Offer.objects, "create", side_effect=legacy):
            self.submit(STAY)
        self.assertIsNone(self.preview(check_out="2027-03-08"))

    def test_package_price_and_calendar_restrictions(self):
        self.submit(PACKAGE)
        result = self.preview(check_out="2027-01-04")
        self.assertEqual(result["campaign"], "new_year")
        self.assertEqual(result["total"], "32000.00")
        self.assertIsNone(self.preview(check_out="2027-01-03"))

    def test_explicit_discount_requires_current_grant_and_selection(self):
        grant = dict(entitlement="retreat-2027", reason="Список")
        self.send(command("grant", enabled=True, **grant), client=self.admin)
        self.submit(RETREAT, rate_id="retreat-pass")
        result = self.preview(check_out="2027-02-02")
        self.assertEqual((result["total"], result["grant"]), ("12000.00", "retreat-2027"))
        self.send(command("grant", enabled=False, **grant), client=self.admin)
        self.assertIsNone(self.preview(check_out="2027-02-02"))
        self.send(command("grant", enabled=True, **grant), client=self.admin)
        self.now.return_value = NOW + timedelta(minutes=15)
        self.assertIsNone(self.preview(check_out="2027-02-02"))

    def test_explicit_rate_survives_cheaper_option_but_not_republication(self):
        self.send(command("grant", enabled=True, entitlement="retreat-2027", reason="Список"),
                  client=self.admin)
        self.submit(RETREAT, rate_id="rate-a")
        self.assertEqual(self.preview(check_out="2027-02-02")["total"], "15000.00")
        self.configure(self.admin.get(HOTEL).json()["config"])
        self.assertIsNone(self.preview(check_out="2027-02-02"))

    def test_sport_respects_stock_and_resets_session(self):
        self.open("sport")
        self.submit(LESSON)
        self.assertEqual(self.preview(participants=3)["total"], "1500.00")
        self.assertIsNone(self.preview(participants=5))
        result = self.preview(kind="membership", participants=4)
        self.assertEqual(result["total"], "12000.00")
        self.assertIsNone(result["calculation"]["session"])

    def test_membership_cannot_invent_a_class_or_session(self):
        self.open("sport")
        self.submit(dict(service="yoga", kind="membership", participants=3))
        self.assertEqual(self.preview(participants=4)["total"], "12000.00")
        self.assertIsNone(self.preview(kind="class"))
        self.assertIsNone(self.preview(kind="class", session_id="slot-2"))
