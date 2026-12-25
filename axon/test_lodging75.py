"""§§3.2.1–5. A fixture limit is not evidence of sold-out dates."""
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .extensions import sales
from .models import Case, Offer, Operation
from .test_alternatives53 import option
from .test_api import Lab, STAY, RETREAT, command, accept
from .test_model_transport import change
from .test_prompt_flow import proposal


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class RoomAvailability(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_MODEL="offline", AXON_OPENAI_API_KEY="synthetic"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))

    def say(self, text, reading):
        self.api.return_value = reading
        event = command("message", text=text)
        reply = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(reply["mode"], "auto", reply)
        return reply

    def test_first_message_then_correct_only_rooms(self):
        first = self.say("2027-01-30 — 2027-02-01, 2 взрослых, без детей, 2 номера",
                         proposal(("check_in", "2027-01-30", "2027-01-30"),
                                  ("check_out", "2027-02-01", "2027-02-01"),
                                  ("adults", "2", "2 взрослых"), ("children_ages", "none", "без детей"),
                                  ("rooms", "2", "2 номера")))
        self.assertEqual(first["reason"], "unsupported_room_count")
        self.assertIn("только один номер", first["reply"])
        self.assertNotIn("дат", first["reply"])
        self.assertFalse(Offer.objects.exists())
        self.assertEqual(Case.objects.get().fields, dict(RETREAT, rooms=2))
        fixed = self.say("Тогда 1 номер", proposal(("rooms", "1", "1 номер")))
        self.assertEqual(Case.objects.get().fields, RETREAT)
        self.assertEqual(fixed["offer"]["total"], "10000.00")
        self.assertFalse(Operation.objects.exists())

    def test_overlapping_total_requires_an_independent_complete_correction(self):
        self.send(command("quote", fields=dict(RETREAT, adults=4, rooms=2)))
        first = proposal(("adults", "2", "нас с женой"), ("rooms", "1", "один номер"))
        second = proposal(("adults", "2", "нас"), ("rooms", "1", "один номер"),
                          ("guest_count", "2", "только нас с женой"))
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [first, second, first]
        event = command("message", text="Посчитайте пока только нас с женой, нам один номер.")
        result = self.send(event)
        self.assertEqual(self.api.call_count, 3, result)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(result["offer"]["total"], "10000.00")
        self.assertEqual(Offer.objects.get().case.fields, RETREAT)
        self.assertFalse(Operation.objects.exists())

    def test_retry_cannot_vote_on_conflicting_values_or_apply_unverified_fields(self):
        for extra, third, calls in (
                ("3", None, 2),
                ("2", proposal(("adults", "3", "нас с женой"), ("rooms", "1", "один номер")), 3),
                ("2", proposal(("rooms", "1", "один номер")), 3)):
            with self.subTest(extra=extra, calls=calls):
                self.open()
                before = dict(RETREAT, adults=4, rooms=2)
                self.send(command("quote", fields=before))
                first = proposal(("adults", "2", "нас с женой"), ("rooms", "1", "один номер"))
                second = proposal(("adults", "2", "нас"), ("rooms", "1", "один номер"),
                                  ("guest_count", extra, "только нас с женой"))
                self.api.reset_mock(side_effect=True)
                self.api.side_effect = [first, second, third]
                self.send(command("message", text="Посчитайте только нас с женой, нам один номер."))
                self.assertEqual(self.api.call_count, calls)
                self.assertFalse(Offer.objects.exists() or Operation.objects.exists())
                self.assertEqual(self.guest.get(self.path).json()["fields"], before)

    def test_partial_message_and_actual_date_restriction(self):
        first = self.say("Нужно 3 номера", proposal(("rooms", "3", "3 номера")))
        self.assertIn("только один номер", first["reply"])
        stay = dict(STAY, check_in="2027-03-14", check_out="2027-03-16")
        blocked = self.send(command("quote", fields=dict(stay, rooms=3)))
        self.assertEqual(blocked["reason"], "unsupported_room_count")
        one = self.send(command("quote", fields={"rooms": 1}))
        self.assertIn("нет доступных вариантов", one["reply"])
        self.assertIn("16.03.2027", one["reply"])
        self.assertNotIn("offer", one)
        self.assertEqual(self.issue({"check_out": "2027-03-15"})["total"], "5000.00")

    def test_read_only_comparison_does_not_record_an_unsupported_variant(self):
        config = sales.template("hotel", "hotel")
        config["assistant"] = sales.starter_guidance("hotel")
        config["assistant"]["calendar"] = dict(start="check_in", end="check_out", weekend=[6, 7], events={})
        self.configure(config)
        self.open()
        first = self.issue(RETREAT)
        result = self.say("А на 2 номера сколько выйдет?", option("original", change("rooms", "2", "2 номера")))
        self.assertIn("только один номер", result["reply"])
        self.assertNotIn("comparisons", Offer.objects.get().case.focus)
        self.assertNotIn("review_action", result)
        self.assertNotIn("review_action", self.guest.get(self.path).json())
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], first["id"])
        self.send(command("quote", fields={"rooms": 2}))
        self.send(accept(first), 409)
        self.assertFalse(Operation.objects.exists())

    def test_only_eligible_matching_rates_can_explain_unavailability(self):
        config = sales.template("hotel", "hotel")
        config["catalog"]["rate-a"]["stock"] = 0
        self.assertEqual(sales.options(config, RETREAT, [], "2026-12-13"), ({}, "stay_unavailable"))
        rates, reason = sales.options(config, RETREAT, ["retreat-2027"], "2026-12-13")
        self.assertEqual((list(rates), reason), (["retreat-pass"], "ok"))
        self.assertEqual(sales.options(config, dict(RETREAT, adults=3), [], "2026-12-13"),
                         ({}, "no_matching_rate"))
        self.assertEqual(sales.options(config, dict(STAY, check_out="2027-01-03"), [], "2026-12-13"),
                         ({}, "package_dates"))
