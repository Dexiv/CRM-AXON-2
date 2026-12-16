"""3.2.1, 3.2.3–3.2.6. Signed Instagram inputs, scripted model and delivery boundaries."""
from datetime import timedelta
import json
import os
from unittest.mock import patch

from django.test import Client, TestCase, override_settings

from . import test_channels as callbacks
from .channels import transport
from .channels.worker import deliver_one, process_one
from .core import openai_provider
from .models import Audit, Channel, ChannelDelivery, ChannelInput, Offer, Operation
from .test_api import Lab, post
from .test_model_transport import answer, change, response


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ChannelOrigins(Lab, TestCase):
    emit = callbacks.Channels.emit
    source = callbacks.Channels.source
    topic = "Зимний отдых"
    dates = {"check_in": "2027-01-14", "check_out": "2027-01-16"}

    def setUp(self):
        super().setUp()
        self.external = Client(enforce_csrf_checks=True)
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.sender = self.enterContext(patch.object(transport, "send"))
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_API_KEY": "synthetic-only",
            "AXON_OPENAI_MODEL": "test-model"}))

    def connect(self, code="hotel"):
        result = post(self.admin, callbacks.API, {"provider": "instagram", "account": "100", "profile": code})
        self.assertEqual(result.status_code, 200, result.content)
        self.hook = result.json()["callback"]
        self.channel = Channel.objects.get(pk=result.json()["id"])
        self.url = f"{callbacks.API}/{self.channel.pk}"
        prefix = f"AXON_CHANNEL_{self.channel.pk.hex.upper()}_"
        os.environ.update({prefix + "SECRET": callbacks.SECRET, prefix + "VERIFY": callbacks.VERIFY,
                           prefix + "TOKEN": "synthetic-only", prefix + "ALLOW_SEND": "1"})
        self.assertEqual(post(self.admin, self.url, {"enabled": True}).status_code, 200)

    def receive(self, key, text, prediction=None, *, sender="200", delay=3, **metadata):
        self.now.return_value += timedelta(seconds=delay)
        payload = callbacks.ig(mid=key, text=text, story=None, sender=sender)
        event = payload["entry"][0]["messaging"][0]
        event["timestamp"] = int(self.now.return_value.timestamp()) * 1000
        event["message"].update(metadata)
        self.emit(payload)
        self.model.reset_mock()
        self.model.return_value = response(prediction or answer("handoff", []))
        self.assertTrue(process_one(self.org.slug, self.channel.pk))
        item = ChannelInput.objects.get(channel=self.channel, external_id=key)
        self.assertEqual(item.state, "done")
        if prediction is None:
            self.model.assert_not_called()
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())
        return item.thread.conversation

    def packet(self):
        # The independent value verifier intentionally omits the topic.
        request = json.loads(self.model.call_args_list[0].args[0])
        return json.loads(request["input"])

    def deliver(self, external_id):
        self.now.return_value += timedelta(seconds=1)
        self.sender.return_value = external_id
        self.assertTrue(deliver_one(self.org.slug, self.channel.pk))
        row = ChannelDelivery.objects.get(external_id=external_id)
        self.assertEqual(row.state, "sent")
        return row

    def ask_year(self):
        self.connect()
        self.source(title=self.topic)
        chat = self.receive("m1", "С 14 по 16 января", answer("clarify", [], "check_in"), delay=0,
                            reply_to={"story": {"id": "300"}})
        self.assertEqual(self.packet()["origin"], self.topic)
        self.assertEqual(chat.case.focus["question"]["key"], "check_in")
        self.assertEqual(chat.case.fields, {})
        return chat

    def enter_year(self, **metadata):
        self.ask_year()
        self.deliver("q1")
        chat = self.receive("m2", "2027", answer(changes=[
            change(key, date, "2027") for key, date in self.dates.items()]), **metadata)
        packet = self.packet()
        self.assertEqual(packet["origin"], self.topic)
        self.assertEqual(packet["asked"], ["check_in"])
        self.assertEqual(packet["clarification"], {"text": "С 14 по 16 января", "asked": "check_in"})
        self.assertEqual(chat.case.fields, self.dates)
        self.assertEqual(chat.mode, "auto")
        self.assertEqual(chat.case.focus["question"]["key"], "adults")
        return chat

    def test_delivery_of_question_about_story_binds_reply_to_partial_period(self):
        self.enter_year(reply_to={"mid": "q1"})
        self.assertNotIn("q1", str(self.packet()))
        self.assertEqual(self.sender.call_count, 1)

    def test_delivered_followup_inherits_the_source_of_the_unquoted_turn(self):
        self.enter_year()
        self.deliver("q2")
        chat = self.receive("m3", "2", answer(changes=[change("adults", "2", "2")]),
                            reply_to={"mid": "q2"})
        self.assertEqual(self.packet()["asked"], ["adults"])
        self.assertEqual(self.packet()["origin"], self.topic)
        self.assertEqual(chat.case.fields, {**self.dates, "adults": 2})
        self.assertEqual(chat.mode, "auto")

    def test_previous_delivered_question_on_same_story_is_not_current_question(self):
        self.enter_year()
        self.deliver("q2")
        chat = self.receive("m3", "2", reply_to={"mid": "q1"})
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, self.dates)
        self.assertFalse(ChannelDelivery.objects.filter(state="queued").exists())

    def test_foreign_receipt_cannot_start_another_peers_request_with_that_story(self):
        self.ask_year()
        self.deliver("q1")
        chat = self.receive("m2", "2027", sender="201", reply_to={"mid": "q1"})
        self.assertEqual(chat.mode, "waiting")
        self.assertFalse(chat.case.fields)
        self.assertNotIn(self.topic, str(chat.case.focus))

    def test_approved_story_cannot_hide_missing_message_reference(self):
        self.connect()
        self.source(title=self.topic)
        chat = self.receive("m1", "2027", reply_to={"story": {"id": "300"}, "mid": "missing"})
        self.assertEqual(chat.mode, "waiting")
        self.assertFalse(ChannelDelivery.objects.exists())

    def test_approved_story_and_different_post_are_not_a_single_source(self):
        self.connect()
        self.source(title=self.topic)
        self.source("301", "Трансфер", kind="post")
        chat = self.receive("m1", "Сколько стоит?", reply_to={"story": {"id": "300"}},
                            attachments=[{"type": "share", "payload": {"ig_post_media_id": "301"}}])
        self.assertEqual(chat.mode, "waiting")
        self.assertFalse(ChannelDelivery.objects.exists())

    def test_replacing_approved_description_at_same_time_cancels_queued_reply(self):
        self.ask_year()
        origin = Audit.objects.get(topic="case.command").payload["origin"]
        self.assertTrue(origin.get("digest"))
        self.assertNotIn(self.topic, str(origin))
        self.source(title="Групповой трансфер")
        self.assertTrue(deliver_one(self.org.slug, self.channel.pk))
        self.assertEqual(ChannelDelivery.objects.get().state, "cancelled")
        self.sender.assert_not_called()

    def test_sport_post_to_story_with_identical_id_preserves_old_fields(self):
        self.connect("sport")
        self.source("300", "Групповая йога", kind="post")
        self.source("300", "Занятия в бассейне", kind="story")
        first = self.receive("m1", "Ходим на йогу втроём", answer(changes=[
            change("service", "yoga", "йогу"), change("participants", "3", "втроём")]),
            attachments=[{"type": "share", "payload": {"ig_post_media_id": "300"}}])
        self.assertEqual(self.packet()["origin"], "Групповая йога")
        self.assertEqual(first.case.fields, {"service": "yoga", "participants": 3})
        self.deliver("q1")
        chat = self.receive("m2", "Разовое", reply_to={"story": {"id": "300"}})
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, first.case.fields)

    def test_changed_source_after_collecting_facts_cannot_reinterpret_old_question(self):
        self.enter_year()
        self.deliver("q2")
        self.source(title="Праздничный банкет")
        chat = self.receive("m3", "2", reply_to={"mid": "q2"})
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, self.dates)

    def test_same_story_id_after_edit_does_not_keep_its_old_business_meaning(self):
        self.enter_year()
        self.deliver("q2")
        self.source(title="Праздничный банкет")
        chat = self.receive("m3", "Нас двое", reply_to={"story": {"id": "300"}})
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, self.dates)
