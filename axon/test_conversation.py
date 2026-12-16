"""Server-level turns, including provider and delivery boundaries. Synthetic data only."""
from datetime import timedelta
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from .channels.worker import process_one
from .core import openai_provider
from .models import Audit, Case, Channel, ChannelDelivery, ChannelInput, Offer, Operation, Profile
from .test_api import HOTEL, Lab, command, post
from .test_intake import General
from .test_knowledge import Editor
from .test_provider import response


@override_settings(AXON_FIXTURES=True)
class SpokenConversation(Editor, Lab, TestCase):
    def fields(self):
        return self.guest.get(self.path).json()["fields"]

    def test_question_survives_faq_pause_and_thanks_without_a_second_quote(self):
        self.publish_faq()
        with patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk)}), \
                patch.object(openai_provider, "provide") as model:
            request = "Здравствуйте! Есть ли свободные номера с 10 по 12 февр., 2взр., 1ном., без детей? И сколько стоит?"
            self.assertIn("год", self.ask(request)["reply"])
            for text in ("Спасибо большое!", "Я ещё думаю", "Где вход?"):
                self.assertNotIn("?", self.ask(text)["reply"])
            offer = self.ask("В 2027-м.")["offer"]
            self.assertEqual(offer["total"], "10000.00")
            self.assertEqual(self.ask("Благодарю!")["mode"], "auto")
            self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], offer["id"])
            self.assertEqual(Offer.objects.count(), 1)
            model.assert_not_called()
        self.assertFalse(Operation.objects.exists())

    def test_group_is_not_an_adult_count_or_an_implicit_product(self):
        result = self.ask("На двоих Стандарт с 10 по 11 февраля есть? Сколько?")
        self.assertIn("годом", result["reply"])
        self.assertEqual(self.fields(), {})
        self.assertIn("category", self.ask("2027, 1 номер")["missing"])
        self.assertEqual(self.fields(), {"check_in": "2027-02-10", "check_out": "2027-02-11", "rooms": 1})
        self.assertNotIn("offer", self.ask("двое взрослых, без детей"))
        self.assertEqual(self.ask("Twin")["offer"]["total"], "5000.00")

    def test_approved_product_survives_a_group_without_guessing_ages(self):
        from .test_phrases import proposal
        term = {"field": "category", "phrase": "Коттедж", "value": "Twin", "in_message": True}
        trial = post(self.admin, HOTEL, proposal([term])).json()
        self.configure(trial["config"])
        self.open()
        self.ask("Коттедж на двоих с 10 по 12 февраля")
        self.assertEqual(self.fields(), {"category": "Twin"})
        self.assertIn("adults", self.ask("2027")["missing"])
        self.assertFalse(Offer.objects.exists())

    def test_whole_utterance_rejects_distributions_and_conditions(self):
        for text in ("2 взр. на номер, 2 номера", "2 взрослых, на номер, 2 номера",
                     "Сколько стоит по 2взр. на 2 номера?", "трое номеров",
                     "Твин на двоих с 10 по 13 февраля, со скидкой",
                     "Твин на двоих с 10 по 13 февраля или с 12 по 14 марта"):
            with self.subTest(text=text):
                self.open()
                self.ask(text)
                self.assertEqual(self.fields(), {})
                self.assertNotIn("dates", Case.objects.get(conversation_id=self.path.split("/")[-1]).focus)
        self.assertFalse(Offer.objects.exists())

    def test_party_disagreement_requires_fresh_evidence_in_both_channels(self):
        for form in (True, False):
            self.open()
            self.ask("На 4 гостей Твин с 10 по 12 февраля")
            if form:
                self.send(command("quote", fields={"rooms": 1}))
                self.ask("2027")
                result = self.send(command("quote", fields={"adults": 2, "children_ages": "none"}))
            else:
                result = self.ask("2027, 2 взрослых, 1 номер, без детей")
            self.assertNotIn("offer", result)
            self.assertIn("гостей было 4", result["reply"])
            self.assertEqual(set(result["missing"]), {"adults", "children_ages"})
            self.assertNotIn("offer", self.send(command("quote")))
            self.assertNotIn("offer", self.ask("2 взрослых"))
            self.assertEqual(self.ask("без детей")["offer"]["total"], "10000.00")

    def test_repeat_amount_preserves_lifetime_and_rechecks_source(self):
        offer = self.issue()
        repeat = self.ask("Напомните, сколько в итоге?")
        self.assertEqual(repeat["offer"], offer)
        self.assertEqual(Offer.objects.count(), 1)
        self.now.return_value += timedelta(minutes=6)
        stale = self.ask("Цена?")
        self.assertEqual(stale["mode"], "waiting")
        self.assertNotIn("offer", stale)
        self.assertNotIn("KGS", stale.get("reply", ""))

    def test_price_question_does_not_erase_an_open_year(self):
        self.ask("Два взрослых, без детей, 1 номер")
        self.ask("С 10 по 12 февраля")
        previous = self.fields()
        self.assertIn("год", self.ask("А сколько стоит?")["reply"])
        self.assertEqual(self.fields(), previous)
        self.assertIn("offer", self.ask("2027"))

    def test_single_explicit_question_links_to_input_and_expires(self):
        for seconds, accepted in ((899, True), (900, False)):
            self.open("sport")
            event = command("message", text="Нужен абонемент на йогу")
            self.assertEqual(self.send(event)["missing"], ["participants"])
            self.ask("Минутку")
            self.now.return_value += timedelta(seconds=seconds)
            reply = command("message", text="тогда двое")
            result = self.send(reply)
            self.assertEqual("offer" in result, accepted)
            log = Audit.objects.get(payload__event=reply["event_id"]).payload
            self.assertEqual(log.get("question_event"), event["event_id"] if accepted else None)

    def test_nights_are_not_rooms_and_do_not_clear_selected_product(self):
        self.ask("Для двоих взрослых, Твин, без детей")
        self.ask("С 6 по 8 августа 2027")
        prior = self.fields()
        self.assertEqual(self.ask("две ночи")["missing"], ["rooms"])
        self.assertEqual(self.fields(), prior)
        self.assertIn("offer", self.ask("один"))

    def test_protect_offer_against_mixed_thanks(self):
        previous = self.issue()
        self.assertEqual(self.ask("Спасибо, но нас теперь трое")["mode"], "waiting")
        self.assertNotEqual(self.guest.get(self.path).json()["offer"], previous)
        self.assertFalse(Operation.objects.exists())

    def test_invalid_then_valid_catalog_identifier(self):
        self.open("sport")
        self.ask("Здравствуйте! Можно записаться на занятие по йоге вдвоём?")
        prior = self.fields()
        self.assertEqual(prior, {"service": "yoga", "participants": 2, "kind": "class"})
        self.assertEqual(self.ask("slot-2")["missing"], ["session_id"])
        self.assertEqual(self.fields(), prior)
        self.assertEqual(self.ask("slot-1")["offer"]["total"], "1000.00")

    def test_count_correction_after_price_invalidates_previous_offer(self):
        self.open("sport")
        self.ask("Абонемент на йогу")
        old = self.ask("Нас трое")["offer"]
        new = self.ask("Не трое, а двое")["offer"]
        self.assertNotEqual(old["id"], new["id"])
        self.assertEqual(new["total"], "6000.00")
        self.assertFalse(Operation.objects.exists())

    def test_messenger_requires_receipt_before_short_reply(self):
        for profile, text, reply, key in (
                ("hotel", "С 10 по 12 февраля", "2027", "check_in"),
                ("sport", "Абонемент на йогу", "три", "participants")):
            for receipt in (False, True):
                with self.subTest(profile=profile, receipt=receipt):
                    channel = Channel.objects.create(tenant=self.org, provider="telegram",
                        account=str(Channel.objects.count()+100),
                        profile=Profile.objects.get(tenant=self.org, code=profile))
                    for i, body in enumerate((text, reply)):
                        item = ChannelInput.objects.create(tenant=self.org, channel=channel,
                            external_id=str(i), sender="123", kind="message", body=body,
                            occurred_at=self.now.return_value)
                        self.assertTrue(process_one("lab", channel.pk))
                        item.refresh_from_db()
                        if not i and receipt:
                            delivery = ChannelDelivery.objects.get(thread=item.thread)
                            delivery.state, delivery.external_id = "sent", "100"
                            delivery.save()
                        self.now.return_value += timedelta(seconds=2)
                    self.assertEqual(key in item.thread.conversation.case.fields, receipt)
        self.assertFalse(Offer.objects.exists())


class PortableConversation(General, TestCase):
    def support(self):
        cfg = json.loads((Path(__file__).parent / "examples/support.json").read_text("utf-8"))
        self.assertEqual(post(self.admin, self.url, {"action": "save", "revision": 2, "config": cfg}).status_code, 200)
        self.publish(3)
        self.open("desk")

    def test_correction_targets_last_number_not_next_question(self):
        self.support()
        self.text("Раздел: Печать")
        self.text("2")
        self.assertEqual(self.text("не 2, а 3")["fields"], {"problem": "Печать", "devices": 3})
        self.assertEqual(self.text("Печать на Сеть")["fields"], {"problem": "Сеть", "devices": 3})

    def test_choice_change_does_not_claim_to_answer_a_count_question(self):
        self.support()
        self.text("Раздел: Печать")
        edit = command("message", text="Сеть вместо Печать")
        self.assertEqual(self.send(edit)["fields"], {"problem": "Сеть"})
        self.assertNotIn("question_event", Audit.objects.get(payload__event=edit["event_id"]).payload)

    def test_model_only_gets_question_and_names_not_previous_values(self):
        self.text("Тема: Тестовая упаковка")
        with patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_API_KEY": "demo",
                                     "AXON_OPENAI_MODEL": "mock"}), \
                patch.object(openai_provider, "_post", return_value=response(
                    {"intent": "update", "changes": [{"field": "subject", "quote": "Доставка"}]})) as call:
            result = self.text("Доставка")
        data = json.loads(json.loads(call.call_args.args[0])["input"])
        self.assertEqual(data["known_fields"], ["subject"])
        self.assertEqual(data["asked"], ["callback"])
        self.assertNotIn("упаковка", str(data))
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"subject": "Тестовая упаковка"})

