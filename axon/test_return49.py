"""3.2.1–3.2.2. A long pause does not close a channel conversation."""
from datetime import timedelta

from django.test import TestCase, override_settings

from . import studio
from .channels.worker import process_one
from .models import Channel, ChannelInput, ChannelThread, Message, Profile
from .test_api import NOW
from .test_lifecycle import Sessions


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=True)
class ChannelReturn(Sessions, TestCase):
    def setUp(self):
        super().setUp()
        self.first = self.process(self.receive("first", "Тема: Озеро"))
        self.original = self.first.conversation
        self.now.return_value = NOW + timedelta(days=365)

    def test_open_thread_keeps_chat_customer_case_and_messages_after_a_year(self):
        studio.change(self.org, self.actor, "main", {"action": "publish", "revision": 2})
        incoming = self.receive("return", "Здравствуйте")
        returned = self.process(incoming)
        self.assertEqual(returned.pk, self.first.pk)
        self.assertIsNone(returned.closed_at)
        self.assertEqual(returned.conversation_id, self.original.pk)
        self.assertEqual(returned.conversation.customer_id, self.original.customer_id)
        self.assertEqual(returned.conversation.version_id, self.original.version_id)
        self.assertEqual(incoming.case_id, self.original.case.pk)
        self.assertEqual(incoming.case.fields["subject"], "Озеро")
        history = Message.objects.filter(tenant=self.org, conversation=self.original, author="client")
        self.assertEqual(list(history.order_by("seq").values_list("body", flat=True)),
                         ["Тема: Озеро", "Здравствуйте"])
        self.assertFalse(process_one(self.org.slug, self.channel.pk))
        self.assertEqual(ChannelThread.objects.count(), 1)

    def test_other_sender_or_channel_profile_does_not_share_the_chat(self):
        sport = Profile.objects.get(tenant=self.org, code="sport")
        second = Channel.objects.create(tenant=self.org, provider="instagram", account="101", profile=sport)
        chats = [self.original]
        for channel, sender in ((self.channel, "201"), (second, self.first.sender)):
            item = ChannelInput.objects.create(tenant=self.org, channel=channel, sender=sender,
                                               external_id="new", kind="message", body="Здравствуйте",
                                               occurred_at=self.now.return_value)
            self.assertTrue(process_one(self.org.slug, channel.pk))
            item.refresh_from_db()
            chat = item.thread.conversation
            self.assertEqual(chat.version.profile_id, channel.profile_id)
            self.assertNotIn("subject", item.case.fields)
            self.assertFalse(Message.objects.filter(conversation=chat, body__contains="Озеро").exists())
            chats.append(chat)
        self.assertEqual(len({chat.pk for chat in chats}), 3)
        self.assertEqual(len({chat.customer_id for chat in chats}), 3)
        self.assertEqual(ChannelThread.objects.filter(closed_at__isnull=True).count(), 3)
