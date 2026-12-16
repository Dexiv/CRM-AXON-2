"""A correction may change the selection, never the meaning of earlier numbers."""
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Audit, Case, CaseEvent, Channel, ChannelDelivery, ChannelInput, Message, Offer, Operation, Profile
from .channels.worker import process_one
from .test_api import BASE, Lab, command, STAY, NOW, accept, post


@override_settings(AXON_FIXTURES=True)
class CompoundFlow(Lab, TestCase):
    def say(self, text):
        return self.send(command("message", text=text))

    def fields(self):
        return self.guest.get(self.path).json()["fields"]

    def test_replace_an_outstanding_quote_and_preserve_evidence(self):
        previous = self.issue()
        text = "Сколько стоит с 10 по 12 февраля для двоих взрослых, один номер, без детей?"
        event = command("message", text=text)
        self.assertIn("год", self.send(event)["reply"])
        self.assertTrue(self.send(event)["duplicate"])
        self.send(accept(previous), 409)
        self.assertEqual(self.fields(), {"adults": 2, "rooms": 1, "children_ages": "none"})
        trace = Audit.objects.get(payload__event=event["event_id"]).payload
        self.assertEqual(text[slice(*trace["interpretation"]["spans"]["adults"])], "двоих")
        self.assertEqual(CaseEvent.objects.filter(event_id=event["event_id"]+"/fields").count(), 1)
        result = self.say("2027")
        self.assertEqual(result["offer"]["total"], "10000.00")
        self.assertFalse(Operation.objects.exists())

    def test_year_plus_extra_details_in_one_message(self):
        self.say("с 10 по 12 марта")
        reply = self.say("2027, двое взрослых, один номер, без детей")
        self.assertEqual(reply["offer"]["total"], "10000.00")
        self.assertEqual(self.fields()["check_in"], "2027-03-10")
        self.assertEqual(self.fields()["check_out"], "2027-03-12")
        self.assertEqual(Case.objects.get().focus, {})

    def test_unknown_category_stays_unresolved_through_form_or_text(self):
        for phrase in ("Нужен Комфорт с 31 декабря 2026 по 2 января 2027",
                       "Нужен Комфорт с 10 по 12 февраля", "Нужен номер Премиум"):
            with self.subTest(phrase=phrase):
                self.open()
                self.say(phrase)
                blocked = self.send(command("quote", fields=STAY))
                self.assertIn("category", blocked["missing"])
                self.assertNotIn("offer", blocked)
                self.assertNotIn("offer", self.say("двое взрослых"))
                self.assertIn("offer", self.say("Твин"))

    def test_quantity_correction_requires_evidence_of_old_and_new(self):
        self.send(command("quote", fields={k: v for k, v in STAY.items() if k != "rooms"}))
        self.say("Нас не двое, а трое взрослых")
        self.assertEqual(self.fields()["adults"], 3)
        self.assertNotIn("offer", self.say("один номер"))
        self.assertEqual(self.say("Не двое, а четверо взрослых")["mode"], "waiting")
        self.assertFalse(Offer.objects.exists())

    def test_unresolved_mixed_correction_retires_old_dates_and_group(self):
        for text in ("С 10 по 12 февраля, нас не двое, а трое взрослых",
                     "10–12 февраля, нас трое", "10–12 февраля, с ребёнком",
                     "с 10 по 12 февраля, ребёнку 6 лет", "10–12 февраля, нас стало трое",
                     "10–12 февраля, мы с малышом",
                     "10–12 февраля, 2 взрослых на номер, 2 номера, без детей"):
            with self.subTest(text=text):
                self.open()
                self.send(command("quote", fields={k: v for k, v in STAY.items() if k != "rooms"}))
                self.assertNotIn("offer", self.say(text))
                self.assertEqual(self.fields(), {})
                self.assertNotIn("offer", self.say("10.02.2027 — 12.02.2027, 1 номер, Twin"))
                self.assertNotIn("adults", self.fields())
        self.assertFalse(Offer.objects.exists())

    def test_unparsed_detail_requires_fresh_group_evidence_even_through_form(self):
        self.send(command("quote", fields={k: v for k, v in STAY.items() if k != "rooms"}))
        self.say("Мы будем с малышом")
        self.assertEqual(set(self.guest.get(self.path).json()["recheck"]), {"adults", "children_ages"})
        result = self.send(command("quote", fields={"rooms": 1, "category": "Twin"}))
        self.assertNotIn("offer", result)
        self.assertEqual(set(result["missing"]), {"adults", "children_ages"})
        self.assertNotIn("offer", self.say("двое взрослых"))
        self.assertEqual(self.admin.get(self.path).json()["recheck"], ["children_ages"])
        self.assertIn("offer", self.say("без детей"))
        self.assertEqual(Case.objects.get().focus, {})

    def test_unclear_group_applies_to_sport_and_draft_too(self):
        response = post(self.admin, BASE + "/profiles/sport", {
            "action": "test_chat", "revision": 2,
            "messages": ["Йога на двоих", "А можно всем вместе?", "абонемент", "три участника"]})
        self.assertEqual(response.status_code, 200, response.content)
        steps = response.json()["steps"]
        self.assertEqual(steps[1]["recheck"], ["participants"])
        self.assertIsNone(steps[2]["calculation"])
        self.assertEqual(steps[3]["recheck"], [])
        self.assertIsNotNone(steps[3]["calculation"])

    def test_per_unit_is_not_a_total_even_after_a_pending_interval(self):
        self.say("10–12 февраля")
        reply = self.say("2027, 2 взрослых на номер, 2 номера, без детей")
        self.assertNotIn("offer", reply)
        self.assertEqual(self.fields(), {})

    def test_unbound_group_size_never_keeps_a_contradicted_price(self):
        for phrase in ("Нас трое", "Будем вчетвером", "Нас будет три человека", "Едут 3 гостя"):
            with self.subTest(phrase=phrase):
                self.open()
                self.send(command("quote", fields={k: v for k, v in STAY.items() if k != "rooms"}))
                self.assertEqual(self.say(phrase)["mode"], "waiting")
                self.assertNotIn("offer", self.say("1 номер"))

    def test_sport_change_invalidates_dependent_session(self):
        self.open("sport")
        self.say("занятие по йоге")
        self.say("Код занятия: slot-1")
        self.say("Вместо йоги хочу плавание")
        self.assertEqual(self.fields(), {"kind": "class", "service": "swimming"})
        self.assertIn("session_id", self.say("2 участника")["missing"])
        self.assertFalse(Offer.objects.exists())

    def test_requested_reschedule_does_not_reuse_slot(self):
        for phrase in ("Давайте поменяем занятие на завтра к 19:30", "Только после 19:30"):
            self.open("sport")
            self.say("занятие по йоге")
            self.say("Код занятия: slot-1")
            self.assertEqual(self.say(phrase)["mode"], "waiting")
            self.assertNotIn("offer", self.say("два участника"))

    def test_untrusted_payment_or_confirmation_is_never_delegated(self):
        with patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk)}), \
                patch.object(openai_provider, "provide") as model:
            for phrase in ("Спишите деньги с карты", "Снимите деньги", "Сразу подтвердите запись на занятие"):
                self.open("sport")
                self.assertEqual(self.say(phrase)["mode"], "waiting")
                self.assertEqual(self.admin.get(self.path).json()["reason"], "operation_needs_staff")
            model.assert_not_called()
        self.assertFalse(Operation.objects.exists())

    def test_external_compound_turn_preserves_facts_but_never_delivers_fixture(self):
        channel = Channel.objects.create(tenant=self.org, provider="telegram", account="100",
                                         profile=Profile.objects.get(tenant=self.org, code="hotel"))
        for key, text in enumerate(("Сколько стоит 10–12 февраля для двух взрослых, 1 номер, без детей?", "2027")):
            item = ChannelInput.objects.create(tenant=self.org, channel=channel, external_id=str(key),
                sender="321", kind="message", body=text, occurred_at=NOW)
            self.assertTrue(process_one("lab", channel.pk))
            item.refresh_from_db()
            if key == 0:
                # Synthetic provider receipt for the question preceding a bare year.
                row = ChannelDelivery.objects.get(state="queued")
                row.state, row.external_id = "sent", "123"
                row.save()
        chat = item.thread.conversation
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields["check_in"], "2027-02-10")
        self.assertEqual(chat.case.fields["rooms"], 1)
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Message.objects.filter(conversation=chat, author="assistant", body__contains="KGS").exists())
