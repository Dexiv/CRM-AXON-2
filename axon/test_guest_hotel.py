"""3.1.2, 3.2.1, 3.2.3. Two stays, signed callbacks, synthetic model and HTTPS."""
from datetime import timedelta
import json
import os
import re
from unittest.mock import patch
from uuid import uuid4

from django.test import Client, TestCase, override_settings

from . import test_channels as callbacks
from .channels import transport
from .channels.worker import deliver_one, process_one
from .core import openai_provider
from .models import Audit, Channel, ChannelDelivery, ChannelInput, Message, Offer, Operation
from .test_api import Lab, post
from .test_model_transport import answer, change, response


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class GuestHotel(Lab, TestCase):
    emit = callbacks.Channels.emit
    process = callbacks.Channels.process
    periods = ("С 14 по 16 января", "С 20 по 22 февраля")

    def setUp(self):
        super().setUp()
        self.external = Client(enforce_csrf_checks=True)
        self.network = self.enterContext(patch.object(transport, "HTTPSConnection", autospec=True))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_API_KEY": "synthetic-only",
            "AXON_OPENAI_MODEL": "synthetic"}))
        self.serial = 300

    def connect(self, provider):
        settings = dict(provider=provider, account="100", profile="hotel")
        created = post(self.admin, callbacks.API, settings)
        self.assertEqual(created.status_code, 200, created.content)
        self.hook = created.json()["callback"]
        self.channel = Channel.objects.get(pk=created.json()["id"])
        prefix = f"AXON_CHANNEL_{self.channel.pk.hex.upper()}_"
        token = "100:mock" if provider == "telegram" else "mock"
        os.environ.update({prefix + "SECRET": callbacks.SECRET, prefix + "VERIFY": callbacks.VERIFY,
                           prefix + "ALLOW_SEND": "1", prefix + "TOKEN": token, prefix + "VERSION": "v27.0"})
        enabled = post(self.admin, f"{callbacks.API}/{self.channel.pk}", {"enabled": True, "guest_choices": True})
        self.assertEqual(enabled.status_code, 200, enabled.content)
        self.assertTrue(enabled.json()["guest_choices"])

    def incoming(self, text, reply=None):
        self.now.return_value += timedelta(seconds=3)
        self.serial += 1
        stamp = int(self.now.return_value.timestamp())
        key = str(self.serial)
        if self.channel.provider == "telegram":
            payload = callbacks.tg(201)
            payload["update_id"] = self.serial
            msg = payload["message"]
            msg.update(message_id=self.serial, date=stamp, text=text)
            if reply:
                msg["reply_to_message"] = {"message_id": int(reply), "chat": msg["chat"],
                                           "from": {"id": 100, "is_bot": True}, "date": stamp - 3}
            key = f"201:{key}"
        elif self.channel.provider == "whatsapp":
            payload = callbacks.wa()
            msg = payload["entry"][0]["changes"][0]["value"]["messages"][0]
            msg.update({"from": "201", "timestamp": str(stamp), "id": key, "text": {"body": text}})
            if reply:
                msg["context"] = {"id": reply}
        else:
            payload = callbacks.ig(key, text, story=None, sender="201", reply=reply)
            payload["entry"][0]["messaging"][0]["timestamp"] = 1000 * stamp
        self.emit(payload)
        self.emit(payload)  # Provider retry before the next worker tick.
        return ChannelInput.objects.get(channel=self.channel, external_id=key)

    def deliver(self):
        self.now.return_value += timedelta(seconds=2)
        self.serial += 1
        key = str(self.serial)
        provider = self.channel.provider
        if provider == "telegram":
            data = {"ok": True, "result": {"message_id": self.serial, "chat": {"id": 201}}}
        elif provider == "whatsapp":
            data = {"messages": [{"id": key}], "contacts": [{"input": "201"}]}
        else:
            data = {"message_id": key, "recipient_id": "201"}
        conn = self.network.return_value
        conn.request.reset_mock()
        receipt = conn.getresponse.return_value
        receipt.status = 200
        receipt.read.return_value = json.dumps(data).encode()
        self.assertTrue(deliver_one("lab", self.channel.pk))
        conn.request.assert_called_once()
        sent = json.loads(conn.request.call_args.kwargs["body"])
        if provider == "telegram":
            self.assertEqual(sent["chat_id"], "201")
            text = sent["text"]
        elif provider == "whatsapp":
            self.assertEqual(sent["to"], "201")
            text = sent["text"]["body"]
        else:
            self.assertEqual(sent["recipient"]["id"], "201")
            text = sent["message"]["text"]
        return ChannelDelivery.objects.get(state="sent", external_id=key), text

    def choose(self, text, case, prediction):
        self.model.reset_mock()
        item = self.incoming(text)
        self.process()
        item.refresh_from_db()
        self.assertEqual((item.state, item.case_id), ("review", None))
        self.assertFalse(Message.objects.filter(conversation=self.chat, body=text).exists())
        delivery, menu = self.deliver()
        self.assertEqual((delivery.selection_for_id, delivery.message_id), (item.pk, None))
        codes = re.findall(r"AX-[A-Z2-9]{6}", menu)
        self.assertEqual(len(codes), 2)
        self.assertNotEqual(*codes)
        for candidate in self.chat.cases.all():
            self.assertNotIn(str(candidate.pk), menu)
        control = self.incoming(codes[case.number - 1], reply=delivery.external_id)
        item.refresh_from_db()
        self.assertEqual((control.state, control.case_id), ("control", None))
        self.assertEqual((item.state, item.case_id), ("queued", case.pk))
        self.model.assert_not_called()
        audit = Audit.objects.get(topic="channel.guest_routed", payload__input=str(item.pk))
        self.assertIsNone(audit.actor_id)
        for field, row in (("case", case), ("control", control), ("delivery", delivery)):
            self.assertEqual(audit.payload[field], str(row.pk))
        self.model.return_value = response(prediction)
        self.process()
        self.assertFalse(process_one("lab", self.channel.pk))
        item.refresh_from_db()
        self.assertEqual((item.state, item.case_id), ("done", case.pk))
        message = Message.objects.get(conversation=self.chat, event_id=f"{item.pk}/client")
        self.assertEqual((message.body, message.case_number), (text, case.number))
        for call in self.model.call_args_list:
            for code in codes:
                self.assertNotIn(code.encode(), call.args[0])
        packet = json.loads(json.loads(self.model.call_args_list[0].args[0])["input"])
        self.assertEqual(packet["text"], text)
        followup, _ = self.deliver()
        self.assertEqual(followup.message.case_number, case.number)
        return packet

    def two_stays(self, provider, target):
        self.connect(provider)
        first = self.incoming(self.periods[0])
        ask_year = answer("clarify", [], "check_in")
        self.model.return_value = response(ask_year)
        self.process()
        self.deliver()
        first.refresh_from_db()
        self.chat = first.thread.conversation
        url = f"{callbacks.API}/{self.channel.pk}/threads/{first.thread_id}/cases"
        result = post(self.admin, url, dict(event_id=str(uuid4()), expected_seq=2, expected_cases=1,
                                           reason="Гость планирует вторую поездку"))
        self.assertEqual(result.status_code, 200, result.content)
        second = self.chat.cases.get(pk=result.json()["case_id"])
        packet = self.choose(self.periods[1], second, ask_year)
        self.assertEqual(packet["asked"], [])
        self.assertFalse(packet.get("clarification"))

        selected, other = (first.case, second) if target == 1 else (second, first.case)
        other.refresh_from_db()
        untouched = (other.fields, other.focus, other.revision)
        dates = ("2027-01-14", "2027-01-16") if target == 1 else ("2027-02-20", "2027-02-22")
        fields = dict(zip(("check_in", "check_out"), dates))
        packet = self.choose("2027", selected, answer(changes=[change(k, v, "2027") for k, v in fields.items()]))
        self.assertEqual(packet["asked"], ["check_in"])
        self.assertEqual(packet["clarification"], {"text": self.periods[target - 1], "asked": "check_in"})
        selected.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(selected.fields, fields)
        self.assertEqual((other.fields, other.focus, other.revision), untouched)
        history = Message.objects.filter(conversation=self.chat, author="client").order_by("seq")
        self.assertEqual(list(history.values_list("case_number", "body")),
                         [(1, self.periods[0]), (2, self.periods[1]), (target, "2027")])
        self.assertEqual(self.chat.cases.count(), 2)
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_telegram_guest_returns_to_january(self):
        self.two_stays("telegram", 1)

    def test_instagram_guest_completes_february(self):
        self.two_stays("instagram", 2)

    def test_whatsapp_guest_returns_to_january(self):
        self.two_stays("whatsapp", 1)
