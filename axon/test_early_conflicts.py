"""Incomplete hotel parties and mixed replies, with scripted model readings."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import model_transport
from .extensions import sales
from .models import Case, CaseEvent, Offer
from .test_api import Lab, NOW, STAY, command


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class EarlyConflictTests(Lab, TestCase):
    def say(self, text, *changes, ask=""):
        readings = [{"intent": "update", "ask": question, "changes": [
            {"field": k, "value": v, "evidence": evidence} for k, v, evidence in changes
        ]} for question in (ask, "")]
        with patch.dict("os.environ", {"AXON_MODEL_ORGS": str(self.org.pk)}), \
             patch.object(model_transport, "_invoke", side_effect=readings):
            return self.send(command("message", text=text))

    def test_conflict_beats_model_date_question_and_corrected_total_keeps_adults(self):
        with patch.object(sales, "options", side_effect=AssertionError("premature search")):
            result = self.say("Всего 2 гостя, 3 взрослых", ("guest_count", "2", "2 гостя"),
                              ("adults", "3", "3 взрослых"), ask="check_in")
            self.assertEqual(result["missing"][0], "guest_count")
            self.assertEqual(Case.objects.get().focus["question"]["key"], "guest_count")
            self.assertEqual(result["reply"].count("?"), 1)
            result = self.say("3", ("guest_count", "3", "3"))
            self.assertNotIn("guest_count", result["missing"])
            self.assertIn("children_ages", result["missing"])
            self.assertEqual(self.guest.get(self.path).json()["fields"], {"guest_count": 3, "adults": 3})
            self.assertEqual(CaseEvent.objects.order_by("seq").last().payload,
                             {"guest_count": 3, "adults": 3})

    def test_confirmed_total_with_category_reopens_breakdown_in_chat_and_form(self):
        for message in (True, False):
            with self.subTest(message=message):
                self.open()
                self.send(command("quote", fields=STAY | {"guest_count": 4}))
                if message:
                    result = self.say("Да, 4 гостя, нужен Twin", ("guest_count", "4", "4 гостя"),
                                      ("category", "Twin", "Twin"))
                else:
                    result = self.send(command("quote", fields={"guest_count": 4, "category": "Twin"}))
                self.assertEqual(result["missing"], ["adults", "children_ages"])
                kept = {k: STAY[k] for k in ("check_in", "check_out", "rooms")}
                self.assertEqual(self.guest.get(self.path).json()["fields"],
                                 kept | {"guest_count": 4, "category": "Twin"})
                self.assertFalse(Offer.objects.exists())

    def test_same_total_with_new_component_keeps_every_consistent_fact(self):
        self.send(command("quote", fields=STAY | {"guest_count": 4}))
        result = self.send(command("quote", fields={"guest_count": 4, "adults": 3, "rooms": 2}))
        self.assertEqual(result["missing"], ["children_ages"])
        self.assertEqual(Case.objects.get().fields["adults"], 3)
        self.assertEqual(Case.objects.get().fields["rooms"], 2)
        self.open()
        self.send(command("quote", fields=STAY | {"guest_count": 4}))
        result = self.send(command("quote", fields={"guest_count": 4, "children_ages": "6,6"}))
        self.assertEqual(result["reason"], "no_match")
        self.assertEqual(self.guest.get(self.path).json()["fields"],
                         STAY | {"guest_count": 4, "children_ages": "6,6"})

    def test_expired_question_cannot_authorize_reset(self):
        self.send(command("quote", fields={"guest_count": 1, "children_ages": "7"}))
        self.now.return_value = NOW + timedelta(minutes=15)
        result = self.send(command("quote", fields={"guest_count": 1, "rooms": 1}))
        self.assertEqual(result["missing"][0], "guest_count")
        self.assertEqual(Case.objects.get().fields["children_ages"], "7")
        result = self.send(command("quote", fields={"guest_count": 1, "rooms": 2}))
        self.assertNotIn("guest_count", result["missing"])
        self.assertEqual(Case.objects.get().fields, {"guest_count": 1, "rooms": 2})

    def test_contradictory_reply_does_not_discard_a_previously_known_age(self):
        self.send(command("quote", fields={"guest_count": 1, "children_ages": "7"}))
        result = self.send(command("quote", fields={"guest_count": 1, "adults": 2}))
        self.assertEqual(result["missing"][0], "guest_count")
        self.assertEqual(Case.objects.get().fields, {"guest_count": 1, "children_ages": "7", "adults": 2})

    def test_possible_partial_party_never_creates_an_absence_code(self):
        fields = STAY | {"guest_count": 2}
        del fields["children_ages"]
        result = self.send(command("quote", fields=fields))
        self.assertEqual(result["missing"], ["children_ages"])
        self.assertNotIn("children_ages", Case.objects.get().fields)
        self.assertFalse(Offer.objects.exists())
