"""Hotel party consistency across messages, forms, preview and offer acceptance."""
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import supply
from .core import model_transport
from .extensions import sales
from .models import Case, Offer, Operation, Profile
from .test_api import Lab, STAY, accept, command


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class GuestCountTests(Lab, TestCase):
    def test_confirming_same_total_reopens_breakdown_instead_of_repeating_question(self):
        for message in (True, False):
            with self.subTest(message=message):
                self.open()
                self.send(command("quote", fields=STAY | {"guest_count": 3}))
                if message:
                    with patch.dict("os.environ", {"AXON_MODEL_ORGS": str(self.org.pk)}), \
                         patch.object(model_transport, "_invoke") as model:
                        model.return_value = {"intent": "update", "ask": "", "changes": [
                            {"field": "guest_count", "value": "3", "evidence": "3"}]}
                        result = self.send(command("message", text="3"))
                else:
                    result = self.send(command("quote", fields={"guest_count": 3}))
                self.assertEqual(result["missing"], ["adults", "children_ages"])
                fields = self.guest.get(self.path).json()["fields"]
                self.assertEqual(fields, {k: STAY[k] for k in ("check_in", "check_out", "rooms")}
                                 | {"guest_count": 3})
                self.assertFalse(Offer.objects.exists())

    def test_message_conflict_survives_an_unrelated_edit_until_total_is_corrected(self):
        self.send(command("quote", fields={"check_in": STAY["check_in"], "check_out": STAY["check_out"],
                                           "rooms": 1, "guest_count": 4}))
        with patch.dict("os.environ", {"AXON_MODEL_ORGS": str(self.org.pk)}), \
             patch.object(model_transport, "_invoke") as model, \
             patch.object(sales, "options", side_effect=AssertionError("unresolved party")):
            model.return_value = {"intent": "update", "ask": "", "changes": [
                {"field": "adults", "value": "2", "evidence": "2 взрослых"},
                {"field": "children_ages", "value": "none", "evidence": "без детей"}]}
            result = self.send(command("message", text="2 взрослых, без детей"))
            self.assertEqual(model.call_count, 2)
            self.assertEqual(result["missing"], ["guest_count"])
            self.assertEqual(result["stage"], "intake")
            self.assertIn("не совпадает", result["reply"])
            self.assertNotIn("KGS", result["reply"])
            result = self.send(command("quote", fields={"category": "Twin"}))
            self.assertEqual(result["missing"], ["guest_count"])
            self.assertEqual(Case.objects.get().fields, STAY | {"guest_count": 4, "category": "Twin"})
            self.assertFalse(Offer.objects.exists())
        offer = self.issue({"guest_count": 2})
        self.assertEqual(offer["calculation"]["guest_count"], 2)
        self.assertEqual(self.send(accept(offer))["stage"], "requested")

    def test_changed_party_cannot_reuse_old_offer_or_infer_absence_of_children(self):
        previous = self.issue(STAY | {"guest_count": 2})
        updated = self.send(command("quote", fields={"guest_count": 3, "adults": 2}))
        self.assertEqual(updated["missing"], ["children_ages"])
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(previous), 409)
        result = self.send(command("quote", fields={"children_ages": "7"}))
        self.assertEqual(result["reason"], "no_match")
        self.assertNotIn("offer", result)
        self.assertFalse(Operation.objects.exists())

    def test_conflict_on_accept_is_atomic(self):
        previous = self.issue()
        request = accept(previous)
        request["fields"]["guest_count"] = 4
        self.send(request, 409)
        self.assertEqual(Case.objects.get().fields, STAY)
        self.assertFalse(Operation.objects.exists())

    def test_no_candidate_in_preview_or_direct_supply_lookup(self):
        obj = Profile.objects.get(code="hotel")
        facts = STAY | {"guest_count": 4}
        self.assertEqual(supply.lookup(obj.draft["profile"], obj.draft["catalog"], facts), {})
        result = sales.preview(obj, {"action": "preview", "steps": [facts, {"guest_count": 2}],
                                     "grants": []}, "2026-12-13")
        self.assertEqual(result["steps"][0], {"missing": ("guest_count",)})
        self.assertIn("ny-package", result["steps"][1]["rates"])
