"""3.2.1, 3.2.3. Signed callbacks, real receipt parser, synthetic network boundaries."""
from datetime import timedelta
import hmac
import json
import os
from unittest.mock import patch

from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .channels import transport
from .channels.worker import deliver_one, process_one
from .core import openai_provider
from .models import CaseEvent, Channel, ChannelDelivery, ChannelInput, Message, Operation, Profile
from .test_api import Lab
from .test_model_transport import answer, change, response


class ReceiptValidation(SimpleTestCase):
    def receive(self, provider, body, recipient="201"):
        with patch.object(transport, "HTTPSConnection", autospec=True) as tls:
            conn = tls.return_value
            reply = conn.getresponse.return_value
            reply.status = 200
            reply.read.return_value = body if type(body) is bytes else json.dumps(body).encode()
            token = "100:fake" if provider == "telegram" else "fake"
            try:
                return transport.send(provider=provider, account="100", token=token, version="v27.0",
                                      recipient=recipient, text="Вопрос")
            finally:
                conn.request.assert_called_once()
                conn.close.assert_called_once()

    def test_telegram_checks_peer_sender_and_message_identity(self):
        result = {"message_id": 301, "chat": {"id": 201, "type": "private"},
                  "from": {"id": 100, "is_bot": True}}
        receipt = {"ok": True, "result": result}
        self.assertEqual(self.receive("telegram", receipt), "301")
        for patch_data in ({"chat": {"id": 202}}, {"chat": {"type": "group", "id": 201}},
                           {"chat": []}, {"from": {"id": 101, "is_bot": True}},
                           {"from": {"id": 100, "is_bot": False}}, {"message_id": 2**63},
                           {"message_id": True}):
            with self.subTest(fields=patch_data), self.assertRaises(transport.Unknown):
                self.receive("telegram", receipt | {"result": result | patch_data})
        for patch_data in ({"ok": False}, {"error_code": 500}, {"error": "unexpected"}):
            with self.subTest(fields=patch_data), self.assertRaises(transport.Unknown):
                self.receive("telegram", receipt | patch_data)

    def test_whatsapp_checks_the_echoed_recipient_and_product(self):
        receipt = {"messaging_product": "whatsapp", "messages": [{"id": "wamid.X="}]}
        for recipient, contact in (("201", {"input": "+201", "wa_id": "201"}),
                                   ("US.TEST", {"input": "US.TEST", "user_id": "US.TEST"}),
                                   ("US.ENT.TEST", {"input": "US.ENT.TEST"})):
            body = receipt | {"contacts": [contact]}
            self.assertEqual(self.receive("whatsapp", body, recipient), "wamid.X=")
        for patch_data in ({"messaging_product": "other"}, {"contacts": []},
                           {"contacts": [{"input": "201"}, {"input": "202"}]},
                           {"contacts": [{"input": "202"}]}, {"contacts": [{}]},
                           {"messages": [{"id": "wamid.X=", "message_status": "held_for_quality_assessment"}]}):
            with self.subTest(fields=patch_data), self.assertRaises(transport.Unknown):
                self.receive("whatsapp", receipt | patch_data)
        with self.assertRaises(transport.Unknown):
            self.receive("whatsapp", receipt | {"contacts": [{"input": "US.A", "user_id": "US.B"}]}, "US.A")

    def test_meta_conflicts_duplicate_keys_and_unaddressable_ids_are_uncertain(self):
        for body in ({"message_id": "x", "messages": [{"id": "other"}]},
                     {"message_id": "x", "error": False}, {"message_id": "x", "success": False},
                     b'{"message_id":"x","message_id":"y"}', b'{"message_id":"x","value":NaN}'):
            with self.subTest(body=body), self.assertRaises(transport.Unknown):
                self.receive("instagram", body)
        for key in ("https://invalid.example/secret", "a?b", "a b", ""):
            for provider, body in (("instagram", {"message_id": key}), ("whatsapp", {"messages": [{"id": key}]})):
                with self.subTest(provider=provider, key=key), self.assertRaises(transport.Unknown):
                    self.receive(provider, body)


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ExplicitReplies(Lab, TestCase):
    period = "С 14 по 16 января"

    def setUp(self):
        super().setUp()
        self.external = Client(enforce_csrf_checks=True)
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.network = self.enterContext(patch.object(transport, "HTTPSConnection", autospec=True))
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_API_KEY": "test-only",
            "AXON_OPENAI_MODEL": "synthetic"}))
        self.sequence = 0

    def connect(self, provider):
        self.channel = Channel.objects.create(tenant=self.org, provider=provider, account="100",
                                              profile=Profile.objects.get(tenant=self.org, code="hotel"))
        self.hook = reverse("channel_hook", args=[self.org.slug, self.channel.pk])
        prefix = f"AXON_CHANNEL_{self.channel.pk.hex.upper()}_"
        self.secret = "synthetic-webhook-secret"
        token = "100:mock" if provider == "telegram" else "mock"
        os.environ.update({prefix + "SECRET": self.secret, prefix + "ALLOW_SEND": "1",
                           prefix + "VERSION": "v27.0", prefix + "TOKEN": token})

    def incoming(self, text, proposal=None, *, peer=201, reply=None, at=None, duplicate=False):
        self.now.return_value += timedelta(seconds=5)
        self.sequence += 1
        stamp = int((at or self.now.return_value).timestamp())
        if self.channel.provider == "telegram":
            incoming_id = 298 + 2 * self.sequence
            msg = {"message_id": incoming_id, "date": stamp, "chat": {"id": peer, "type": "private"},
                   "from": {"id": peer, "is_bot": False}, "text": text}
            if reply is not None:
                msg["reply_to_message"] = {"message_id": int(reply), "chat": msg["chat"], "date": stamp - 1,
                                           "from": {"id": 100, "is_bot": True}, "text": "ignored-quote"}
            data = {"update_id": self.sequence, "message": msg}
            external = f"{peer}:{incoming_id}"
        else:
            external = f"wamid.input.{self.sequence}"
            msg = {"from": str(peer), "type": "text", "id": external,
                   "timestamp": str(stamp), "text": {"body": text}}
            if reply is not None:
                msg["context"] = {"id": reply}
            value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": "100"}, "messages": [msg]}
            data = {"object": "whatsapp_business_account", "entry": [
                {"changes": [{"field": "messages", "value": value}]}]}
        raw = json.dumps(data).encode()
        headers = ({"HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN": self.secret} if self.channel.provider == "telegram"
                   else {"HTTP_X_HUB_SIGNATURE_256": "sha256=" + hmac.digest(self.secret.encode(), raw, "sha256").hex()})
        if proposal:
            self.model.return_value = response(proposal)
        for attempt in range(2 if duplicate else 1):
            result = self.external.post(self.hook, raw, content_type="application/json", **headers)
            self.assertEqual(result.status_code, 200, result.content)
            self.assertIs(process_one("lab", self.channel.pk), attempt == 0)
        item = ChannelInput.objects.get(channel=self.channel, external_id=external)
        self.assertEqual(item.state, "done")
        chat = item.thread.conversation
        self.assertIsNone(chat.pending_input)
        self.assertEqual(Message.objects.filter(conversation=chat, event_id=f"{item.pk}/client").count(), 1)
        return chat

    def question(self, provider, *, deliver=True, peer=201):
        self.connect(provider)
        self.incoming(self.period, answer("clarify", [], "check_in"), peer=peer)
        if deliver:
            self.deliver("301", peer)

    def deliver(self, key, peer=201, *, mismatch=False):
        self.now.return_value += timedelta(seconds=3)
        receipt = self.network.return_value.getresponse.return_value
        receipt.status = 200
        recipient = peer + int(mismatch)
        if self.channel.provider == "telegram":
            data = {"ok": True, "result": {"message_id": int(key), "chat": {"id": recipient, "type": "private"}}}
        else:
            data = {"messages": [{"id": key}], "contacts": [{"input": str(recipient)}]}
        receipt.read.return_value = json.dumps(data).encode()
        row = ChannelDelivery.objects.get(thread__channel=self.channel, thread__sender=str(peer), state="queued")
        self.assertTrue(deliver_one("lab", self.channel.pk))
        row.refresh_from_db()
        self.assertEqual((row.state, row.external_id), ("unknown", "") if mismatch else ("sent", key))

    def accept_year(self, peer=201):
        proposal = answer(changes=[change("check_in", "2027-01-14", "2027"),
                                   change("check_out", "2027-01-16", "2027")])
        self.model.reset_mock()
        chat = self.incoming("2027", proposal, peer=peer, reply="301", duplicate=True)
        self.assertEqual(chat.mode, "auto")
        self.assertEqual(chat.case.fields, {"check_in": "2027-01-14", "check_out": "2027-01-16"})
        self.assertEqual(self.model.call_count, 2)
        for call in self.model.call_args_list:
            packet = json.loads(json.loads(call.args[0])["input"])
            self.assertEqual(packet["asked"], ["check_in"])
            self.assertEqual(packet["clarification"], {"text": self.period, "asked": "check_in"})
            self.assertNotIn(b"ignored-quote", call.args[0])
        self.assertEqual(ChannelDelivery.objects.filter(conversation=chat, state="queued").count(), 1)

    def reject_year(self, **options):
        self.model.reset_mock()
        chat = self.incoming("2027", duplicate=True, **options)
        self.model.assert_not_called()
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, {})
        self.assertEqual(CaseEvent.objects.filter(case=chat.case, kind="handoff").count(), 1)
        self.assertFalse(Operation.objects.filter(case=chat.case).exists())
        seq = Message.objects.get(conversation=chat, author="client", body="2027").seq
        self.assertFalse(Message.objects.filter(conversation=chat, author="assistant", seq__gt=seq).exists())

    def test_signed_telegram_reply_uses_exact_question_without_copying_quoted_text(self):
        self.question("telegram")
        self.accept_year()

    def test_signed_whatsapp_reply_uses_exact_question_and_duplicate_is_inert(self):
        self.question("whatsapp")
        self.accept_year()

    def test_telegram_same_receipt_number_is_scoped_to_the_peer(self):
        self.question("telegram")
        self.reject_year(peer=202, reply="301")
        self.accept_year(peer=201)

    def test_older_question_does_not_authorize_an_answer_to_a_newer_question(self):
        self.question("telegram")
        self.accept_year()
        self.deliver("303")
        self.model.reset_mock()
        chat = self.incoming("2", reply="301", duplicate=True)
        self.model.assert_not_called()
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, {"check_in": "2027-01-14", "check_out": "2027-01-16"})

    def test_queued_reply_is_not_a_receipt(self):
        self.question("telegram", deliver=False)
        self.reject_year(reply="301")
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.network.assert_not_called()

    def test_invalid_receipt_blocks_reuse_and_automatic_resend(self):
        self.question("whatsapp", deliver=False)
        self.deliver("301", mismatch=True)
        self.reject_year(reply="301")
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.network.assert_called_once()

    def test_unknown_id_cannot_fall_back_to_the_most_recent_delivered_question(self):
        self.question("whatsapp")
        self.reject_year(reply="wamid.missing")

    def test_late_webhook_cannot_prove_a_response_to_a_future_delivery(self):
        self.question("whatsapp")
        self.reject_year(reply="301", at=self.now.return_value - timedelta(seconds=1))

    def test_expired_question_cannot_be_reactivated_by_its_receipt(self):
        self.question("telegram")
        self.now.return_value += timedelta(minutes=16)
        self.reject_year(reply="301")
