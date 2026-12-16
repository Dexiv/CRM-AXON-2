"""Synthetic conversations crossing interpretation, case memory and the channel queue."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from .channels.worker import process_one
from .extensions import sales, sales_flow
from .models import Case, CaseEvent, Channel, ChannelInput, Conversation, Message, Offer, Profile
from .test_api import Lab, NOW, RETREAT, STAY, accept, command


@override_settings(AXON_FIXTURES=True)
class SalesSafetyTests(Lab, TestCase):
    def chat(self):
        return Conversation.objects.get(tenant=self.org, pk=self.path.rsplit("/", 1)[1])

    def say(self, text):
        reply = self.send(command("message", text=text))
        self.assertFalse(reply["interpreting"])
        self.assertIsNone(self.chat().pending_input)
        return reply

    def test_past_arrival_keeps_valid_facts_and_can_be_fixed_in_one_turn(self):
        previous = self.issue()
        self.send(command("quote", fields={"check_in": "2025-12-31"}), 400)
        self.assertEqual(self.chat().case.fields, STAY)
        reply = self.say("Заезд: 2025-12-31; Возраст детей: нет")
        self.assertEqual(reply["missing"], ["check_in"])
        self.assertIn("365", reply["reply"])
        self.assertEqual(self.chat().case.fields, {k: v for k, v in STAY.items() if k != "check_in"})
        self.send(accept(previous), 409)
        self.assertEqual(self.say("Заезд: 2026-12-31")["offer"]["rate_id"], "ny-package")

    def test_bad_departure_or_ages_never_become_a_quote(self):
        reply = self.say("Заезд: 2026-12-31; Выезд: 2026-12-30; Взрослые: 2; Номера: 1; Возраст детей: 25")
        self.assertCountEqual(reply["missing"], ["check_out", "children_ages"])
        self.assertEqual(self.chat().case.fields, {"check_in": STAY["check_in"], "adults": 2, "rooms": 1})
        reply = self.say("Выезд: 2027-05-01; Возраст детей: нет")
        self.assertEqual(reply["missing"], ["check_out"])
        self.assertFalse(Offer.objects.exists())
        self.assertIn("offer", self.say("Выезд: 2027-01-02"))

    def test_sport_contradiction_does_not_select_a_membership_or_invent_a_slot(self):
        self.open("sport")
        reply = self.say("Услуга: yoga; Вид услуги: membership; Код занятия: slot-1; Число участников: 2")
        self.assertEqual(reply["missing"], ["kind"])
        self.assertEqual(self.chat().case.fields, {"service": "yoga", "participants": 2})
        self.assertEqual(self.say("Вид услуги: class; Код занятия: two words")["missing"], ["session_id"])
        self.assertFalse(Offer.objects.exists())
        self.assertEqual(self.say("Код занятия: slot-1")["offer"]["rate_id"], "yoga-class")
        msg = Message.objects.filter(author="assistant").latest("seq")
        self.assertFalse(sales_flow.delivery_allowed(self.chat(), msg))

    def test_incompatible_source_finishes_the_turn_once_and_preserves_accepted_fields(self):
        request = command("message", text="Заезд: 2026-12-31; Выезд: 2027-01-02; Взрослые: 2; "
                                        "Номера: 1; Возраст детей: нет")
        with patch.object(sales, "options", side_effect=ValueError("unavailable")):
            self.assertEqual(self.send(request)["mode"], "waiting")
        self.assertTrue(self.send(request)["duplicate"])
        self.assertIsNone(self.chat().pending_input)
        self.assertEqual(Case.objects.get().fields, STAY)
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload["reason"], "pricing_unavailable")
        self.assertFalse(Offer.objects.exists())

    def test_channel_question_allowed_and_fixture_price_denied(self):
        channel = Channel.objects.create(tenant=self.org, provider="instagram", account="100",
                                         profile=Profile.objects.get(tenant=self.org, code="hotel"))
        for key, text, allowed in [
            ("one", "Заезд: 2025-12-31; Выезд: 2027-01-02; Взрослые: 2; Номера: 1; Возраст детей: нет", True),
            ("two", "Заезд: 2026-12-31", False),
        ]:
            item = ChannelInput.objects.create(tenant=self.org, channel=channel, external_id=key,
                                               sender="200", kind="message", body=text, occurred_at=NOW)
            self.assertTrue(process_one("lab", channel.pk))
            self.assertFalse(process_one("lab", channel.pk))
            item.refresh_from_db()
            self.assertEqual(item.state, "done")
            chat = item.thread.conversation
            self.assertIsNone(chat.pending_input)
            msg = Message.objects.filter(conversation=chat, event_id=f"{item.pk}/assistant").first()
            if allowed:
                self.assertTrue(sales_flow.delivery_allowed(chat, msg))
            else:
                self.assertIsNone(msg)
                self.assertEqual(chat.mode, "waiting")
                self.assertEqual(chat.case.fields, STAY)
        self.assertFalse(Offer.objects.exists())

    def test_delivery_rechecks_revocation_expiry_and_replacement(self):
        grant = dict(entitlement="retreat-2027", reason="Список")
        self.send(command("grant", enabled=True, **grant), client=self.admin)
        self.assertEqual(self.issue(RETREAT)["rate_id"], "retreat-pass")
        msg = Message.objects.get(author="assistant")
        self.send(command("grant", enabled=False, **grant), client=self.admin)
        with patch.object(sales_flow, "visible", side_effect=AssertionError("revoked")):
            self.assertFalse(sales_flow.delivery_allowed(self.chat(), msg))
        self.issue(RETREAT)
        self.assertFalse(sales_flow.delivery_allowed(self.chat(), msg))
        current = Message.objects.filter(author="assistant").latest("seq")
        self.now.return_value = NOW + timedelta(minutes=5)
        with patch.object(sales, "options", side_effect=AssertionError("expired")):
            self.assertFalse(sales_flow.delivery_allowed(self.chat(), current))
