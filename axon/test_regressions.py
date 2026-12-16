"""Synthetic cross-layer checks for evidence binding, handoff and delivery."""
from datetime import timedelta
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .channels import transport
from .channels.worker import deliver_one, process_one
from .core import openai_provider
from .lab import assistant
from .lab.vocabulary import language
from .models import Audit, Channel, ChannelDelivery, ChannelInput, Conversation, Message, Offer, Profile
from .recovery import expire_one
from .test_api import BASE, NOW, Lab, command
from .test_provider import response
from .workflow import Pending


@override_settings(AXON_FIXTURES=True)
class HandoffDeliveryTests(Lab, TestCase):
    def test_external_channels_handoff_before_fixture_quotes_or_conditions(self):
        for provider, kind, body in (
            ("instagram", "hotel", "Заезд: 2026-12-31; Выезд: 2027-01-03; "
                                   "Взрослые: 2; Номера: 1; Возраст детей: нет"),
            ("whatsapp", "hotel", "Заезд: 2026-12-31; Выезд: 2027-01-02; "
                                  "Взрослые: 2; Номера: 1; Возраст детей: нет"),
            ("telegram", "sport", "Услуга: yoga; Вид услуги: class; Код занятия: slot-1; "
                                  "Число участников: 2"),
        ):
            with self.subTest(provider=provider):
                channel = Channel.objects.create(tenant=self.org, provider=provider, account="100",
                                                 profile=Profile.objects.get(tenant=self.org, code=kind))
                item = ChannelInput.objects.create(tenant=self.org, channel=channel, external_id="m1",
                                                   kind="message", sender="200", body=body, occurred_at=NOW)
                with patch.dict(os.environ, {"AXON_MODEL_ORGS": ""}):
                    self.assertTrue(process_one("lab", channel.pk))
                item.refresh_from_db()
                chat = item.thread.conversation
                self.assertEqual(chat.mode, "waiting")
                self.assertTrue(chat.case.fields)
                self.assertIsNone(chat.pending_input)
                self.assertFalse(Offer.objects.filter(case=chat.case).exists())
                self.assertFalse(Message.objects.filter(conversation=chat, author="assistant").exists())
                self.assertFalse(ChannelDelivery.objects.filter(conversation=chat).exists())

    def failed_first_message(self, provider, *, interrupted=False):
        channel = Channel.objects.create(tenant=self.org, provider=provider, account="100",
                                         profile=Profile.objects.get(tenant=self.org, code="hotel"))
        item = ChannelInput.objects.create(tenant=self.org, channel=channel, external_id="m1",
                                           kind="message", sender="200", body="Нужны подробности",
                                           occurred_at=NOW)
        if interrupted:
            with patch.object(Pending, "resolve", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                process_one("lab", channel.pk)
            self.now.return_value = NOW + timedelta(seconds=60)
            self.assertTrue(expire_one("lab"))
        else:
            with patch.object(Pending, "resolve", side_effect=RuntimeError("temporary")):
                self.assertTrue(process_one("lab", channel.pk))
        item.refresh_from_db()
        self.assertEqual(item.state, "failed")
        chat = item.thread.conversation
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(Message.objects.get(conversation=chat, author="client").body, item.body)
        self.assertFalse(ChannelDelivery.objects.exists())
        self.path = f"{BASE}/chats/{chat.pk}"
        self.send(command("take"), client=self.admin)
        self.send(command("reply", text="Здравствуйте"), client=self.admin)
        return channel

    def deliver(self, channel, expected):
        prefix = f"AXON_CHANNEL_{channel.pk.hex.upper()}_"
        with patch.dict(os.environ, {prefix + "TOKEN": "mock-only", prefix + "ALLOW_SEND": "1"}), \
                patch.object(transport, "send", return_value="m2") as fake:
            self.assertTrue(deliver_one("lab", channel.pk))
            self.assertFalse(deliver_one("lab", channel.pk))
        self.assertEqual(ChannelDelivery.objects.get().state, expected)
        if expected == "sent":
            fake.assert_called_once()
            self.assertEqual(fake.call_args.kwargs["recipient"], "200")
            self.assertEqual(fake.call_args.kwargs["text"], "Здравствуйте")
        else:
            fake.assert_not_called()

    def test_instagram_after_worker_crash(self):
        self.deliver(self.failed_first_message("instagram", interrupted=True), "sent")

    def test_whatsapp_after_interpretation_error(self):
        self.deliver(self.failed_first_message("whatsapp"), "sent")

    def test_recovery_does_not_extend_the_reply_window(self):
        channel = self.failed_first_message("instagram", interrupted=True)
        self.now.return_value = NOW + timedelta(hours=24)
        self.deliver(channel, "cancelled")

    def test_failed_row_without_its_own_client_message_cannot_open_a_window(self):
        channel = self.failed_first_message("whatsapp")
        original = ChannelInput.objects.get(channel=channel)
        self.now.return_value = NOW + timedelta(hours=24)
        ChannelInput.objects.create(tenant=self.org, channel=channel, thread=original.thread, sender="200",
                                    external_id="m2", kind="message", body=original.body, state="failed",
                                    occurred_at=self.now.return_value)
        self.deliver(channel, "cancelled")


@override_settings(AXON_FIXTURES=True)
class EvidenceBindingTests(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_API_KEY": "mock-only",
            "AXON_OPENAI_MODEL": "fixture-model",
        }))
        self.remote = self.enterContext(patch.object(openai_provider, "_post"))

    def test_literal_text_and_choice_still_need_the_right_subject(self):
        for profile, text, field, quote in (
            ("hotel", "Едут 3 гостя", "children_ages", "3"),
            ("hotel", "Есть ли что-то кроме Twin", "category", "Twin"),
            ("sport", "Цена 7 сом", "session_id", "7"),
            ("sport", "В прошлый раз был на yoga, теперь хочу плавание", "service", "yoga"),
        ):
            with self.subTest(field=field):
                self.open(profile)
                if field == "session_id":
                    self.send(command("quote", fields={"service": "yoga", "kind": "class", "participants": 2}))
                chat = Conversation.objects.get(pk=self.path.rsplit("/", 1)[1])
                before = chat.case.fields
                raw = response({"intent": "update", "changes": [{"field": field, "quote": quote}]})
                counts = {"input_tokens": 100, "output_tokens": 10}
                self.remote.return_value = {**raw, "usage": counts}
                # Exercise validation independently even if the local route skips the model.
                p = chat.version.config["profile"]
                missing = (["session_id"] if field == "session_id" else
                           [f["id"] for f in p["fields"] if "quote" in f["required"]])
                proposal = assistant.interpret(
                    openai_provider.provide, turn_id="direct", text=text, fields=p["fields"],
                    facts=before, missing=missing, private={"contact"}, lexicon=language(p), today=NOW.date())
                self.assertEqual((proposal.intent, proposal.reason, proposal.patch, proposal.attempts),
                                 ("handoff", "invalid_response", {}, 3))
                self.remote.reset_mock()
                request = command("message", text=text)
                reply = self.send(request)
                self.assertTrue(self.send(request)["duplicate"])
                chat.refresh_from_db()
                self.assertEqual(chat.case.fields, before)
                self.assertIsNone(chat.pending_input)
                self.assertFalse(Offer.objects.filter(case=chat.case).exists())
                trace = Audit.objects.get(topic="case.command", payload__event=request["event_id"])
                interpretation = trace.payload["interpretation"]
                usage = interpretation["usage"]
                if field == "session_id":
                    self.assertEqual(self.remote.call_count, 3)
                    self.assertEqual(reply["mode"], "waiting")
                    self.assertEqual(interpretation["reason"], "invalid_response")
                    self.assertEqual(usage["calls"], [{"model": "fixture-model", **counts}] * 3)
                    self.assertIsNone(usage["external_cost"])
                else:
                    self.remote.assert_not_called()
                    self.assertEqual(reply["mode"], "auto")
                    self.assertEqual(interpretation["intent"], "clarify")
                    self.assertEqual((usage["calls"], usage["external_cost"]), ([], 0))

    def test_explicit_handoff_or_refusal_beats_model_even_with_one_missing_field(self):
        self.remote.return_value = response({"intent": "handoff", "changes": []})
        for text, mode in (("Не надо оператора", "auto"), ("Свяжите с менеджером, не могу", "waiting")):
            with self.subTest(text=text):
                self.open("sport")
                self.send(command("quote", fields={"service": "yoga", "kind": "class", "participants": 2}))
                result = self.send(command("message", text=text))
                self.assertEqual(result["mode"], mode)
                self.remote.assert_not_called()
