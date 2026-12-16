"""Synthetic Telegram webhook to CRM and outbox. Both HTTP boundaries are replaced."""
from datetime import timedelta
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.test import Client, TestCase, override_settings

from .channels import transport
from .channels.worker import deliver_one, process_one
from .core import openai_provider
from .models import CaseEvent, Channel, ChannelDelivery, ChannelInput, Offer, Operation, Submission
from .test_api import BASE, Lab, post
from .test_model_transport import answer, change, response


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class PromptChannel(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.external = Client(enforce_csrf_checks=True)
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.sender = self.enterContext(patch.object(transport, "send", side_effect=["301", "302", "303"]))
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_API_KEY": "synthetic-only",
            "AXON_OPENAI_MODEL": "synthetic-model"}))
        self.sequence = 0

    def connect(self, code):
        if code == "apparel":
            cfg = json.loads((Path(__file__).parent / "examples/apparel.json").read_text(encoding="utf-8"))
            for action in ({"action": "create", "revision": 0, "template": "general"},
                           {"action": "save", "revision": 1, "config": cfg},
                           {"action": "publish", "revision": 2}):
                result = post(self.admin, BASE + "/profiles/" + code, action)
                self.assertEqual(result.status_code, 200, result.content)
        path = BASE + "/channels"
        result = post(self.admin, path, {"provider": "telegram", "account": "100", "profile": code})
        self.assertEqual(result.status_code, 200, result.content)
        self.hook = result.json()["callback"]
        self.channel = Channel.objects.get(pk=result.json()["id"])
        prefix = f"AXON_CHANNEL_{self.channel.pk.hex.upper()}_"
        os.environ.update({prefix + "SECRET": "telegram-test-secret", prefix + "TOKEN": "100:test",
                           prefix + "ALLOW_SEND": "1"})
        result = post(self.admin, path + "/" + str(self.channel.pk), {"enabled": True})
        self.assertEqual(result.status_code, 200, result.content)

    def incoming(self, text, proposal=None, *, occurred=None, reply=None):
        self.sequence += 1
        self.now.return_value += timedelta(seconds=5)
        payload = {"update_id": self.sequence, "message": {
            "message_id": self.sequence, "date": int((occurred or self.now.return_value).timestamp()),
            "chat": {"id": 201, "type": "private"}, "from": {"id": 201, "is_bot": False}, "text": text}}
        if reply is not None:
            msg = payload["message"]
            msg["reply_to_message"] = {"message_id": reply, "chat": msg["chat"], "date": msg["date"] - 1,
                                       "from": {"id": 100, "is_bot": True}, "text": "ignored-quote"}
        result = self.external.post(self.hook, payload, content_type="application/json",
                                    HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="telegram-test-secret")
        self.assertEqual(result.status_code, 200, result.content)
        if proposal is not None:
            self.model.return_value = response(proposal)
        self.assertTrue(process_one("lab", self.channel.pk))
        item = ChannelInput.objects.get(channel=self.channel, external_id=f"201:{self.sequence}")
        self.assertEqual(item.state, "done")
        self.assertIsNone(item.thread.conversation.pending_input)
        return item.thread.conversation.case

    def deliver(self):
        self.now.return_value += timedelta(seconds=3)
        row = ChannelDelivery.objects.get(state="queued")
        self.assertTrue(deliver_one("lab", self.channel.pk))
        row.refresh_from_db()
        self.assertEqual(row.state, "sent")
        self.assertEqual(self.sender.call_args.kwargs["text"], row.message.body)
        self.assertEqual(self.sender.call_args.kwargs["recipient"], "201")

    def packet(self, index=-1):
        return json.loads(json.loads(self.model.call_args_list[index].args[0])["input"])

    def transferred(self, case, reason):
        event = CaseEvent.objects.get(case=case, kind="handoff")
        self.assertEqual(event.payload, {"reason": reason})
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(Submission.objects.exists())

    def test_reply_to_earlier_delivered_question_after_other_field(self):
        self.connect("apparel")
        self.incoming("Худи", answer(changes=[change("item", "Худи", "Худи")], ask="quantity"))
        self.deliver()
        self.incoming("Синий", answer(changes=[change("color", "Синий", "Синий")], ask="size"))
        self.deliver()
        case = self.incoming("2", answer(changes=[change("quantity", "2", "2")]), reply=301)
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertNotIn("ignored-quote", str(self.packet()))
        self.assertEqual(case.fields, {"item": "Худи", "color": "Синий", "quantity": 2})
        self.assertEqual(case.focus["question"]["key"], "size")

    def test_quote_of_delivered_question_while_same_question_is_queued(self):
        self.connect("apparel")
        self.incoming("Худи", answer(changes=[change("item", "Худи", "Худи")], ask="quantity"))
        self.deliver()
        self.incoming("Синий", answer(changes=[change("color", "Синий", "Синий")], ask="quantity"))
        case = self.incoming("2", answer(changes=[change("quantity", "2", "2")]), reply=301)
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertEqual(case.fields["quantity"], 2)
        self.assertEqual(self.sender.call_count, 1)

    def test_apparel_keeps_public_selection_and_stops_before_private_address(self):
        self.connect("apparel")
        text = "Хочу худи M, цвет синий"
        selection = {"item": "Худи", "size": "M", "color": "Синий"}
        case = self.incoming(text, answer(changes=[change("item", "Худи", "худи"),
            change("size", "M", "M"), change("color", "Синий", "синий")], ask="quantity"))
        self.assertEqual(case.fields, selection)
        self.assertIn("одежд", self.packet()["instructions"])
        self.deliver()
        case = self.incoming("2", answer(changes=[change("quantity", "2", "2")]))
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertEqual(self.packet()["facts"], selection)
        self.assertEqual(case.fields, selection | {"quantity": 2})
        self.deliver()
        case = self.incoming("Доставка", answer(changes=[change("fulfillment", "Доставка", "Доставка")]))
        self.assertEqual(case.fields, selection | {"quantity": 2, "fulfillment": "Доставка"})
        self.transferred(case, "needs_secure_form")
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.assertEqual(self.sender.call_count, 2)
        self.assertEqual(self.model.call_count, 3)
        for call in self.model.call_args_list:
            self.assertNotIn(b"shipping_address", call.args[0])
            self.assertNotIn(b"telegram-test-secret", call.args[0])

    def ask_period(self):
        self.connect("hotel")
        self.period = "С 14 по 16 января"
        self.incoming(self.period, answer("clarify", [], "check_in"))
        self.dates = answer(changes=[change("check_in", "2027-01-14", "2027"),
                                     change("check_out", "2027-01-16", "2027")])

    def test_delivered_question_allows_short_year_then_price_requires_source(self):
        self.ask_period()
        self.deliver()
        case = self.incoming("2027", self.dates)
        self.assertEqual(self.model.call_count, 3)
        for index in (1, 2):
            self.assertEqual(self.packet(index)["asked"], ["check_in"])
            self.assertEqual(self.packet(index)["clarification"], {"text": self.period, "asked": "check_in"})
        self.assertEqual(case.fields, {"check_in": "2027-01-14", "check_out": "2027-01-16"})
        self.deliver()
        case = self.incoming("2 взрослых, 1 номер, без детей", answer(changes=[
            change("adults", "2", "2"), change("rooms", "1", "1"),
            change("children_ages", "none", "без детей")]))
        self.transferred(case, "pricing_unavailable")
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.assertEqual(self.sender.call_count, 2)

    def reject_year_without_context(self, **options):
        case = self.incoming("2027", self.dates, **options)
        self.assertEqual(self.model.call_count, 4)
        for index in (1, 2, 3):
            self.assertEqual(self.packet(index)["asked"], [])
            self.assertNotIn("clarification", self.packet(index))
        self.assertEqual(case.fields, {})
        self.transferred(case, "invalid_response")

    def test_queued_question_does_not_bind_year_or_survive_handoff(self):
        self.ask_period()
        self.reject_year_without_context()
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.assertEqual(ChannelDelivery.objects.get().state, "cancelled")
        self.sender.assert_not_called()

    def test_uncertain_telegram_receipt_does_not_bind_year_or_cause_resend(self):
        self.ask_period()
        self.sender.side_effect = transport.Unknown()
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.assertEqual(ChannelDelivery.objects.get().state, "unknown")
        self.reject_year_without_context()
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.sender.assert_called_once()

    def test_late_webhook_for_reply_written_before_delivery_has_no_context(self):
        self.ask_period()
        before = self.now.return_value + timedelta(seconds=1)
        self.deliver()
        self.reject_year_without_context(occurred=before)

    def test_expired_question_does_not_replay_earlier_text(self):
        self.ask_period()
        self.deliver()
        self.now.return_value += timedelta(minutes=15)
        self.reject_year_without_context()

    def test_verification_disagreement_leaves_no_partial_period(self):
        self.ask_period()
        self.deliver()
        self.model.side_effect = [response(self.dates), response(answer("clarify", []))]
        case = self.incoming("2027")
        self.assertEqual(case.fields, {})
        self.transferred(case, "verification_failed")
        self.assertFalse(deliver_one("lab", self.channel.pk))

    def test_org_without_model_permission_transfers_without_network(self):
        self.connect("hotel")
        os.environ["AXON_MODEL_ORGS"] = ""
        case = self.incoming("Нужен номер")
        self.transferred(case, "model_disabled")
        self.model.assert_not_called()
        self.assertFalse(ChannelDelivery.objects.exists())

    def test_transport_error_is_not_retried_as_invalid_customer_data(self):
        self.connect("apparel")
        self.model.side_effect = TimeoutError("test")
        case = self.incoming("Сколько стоит худи?")
        self.transferred(case, "provider_error")
        self.model.assert_called_once()
        self.assertFalse(ChannelDelivery.objects.exists())
