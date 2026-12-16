"""Synthetic crashes and competing recoveries against the real PostgreSQL lock path."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.management import CommandError, call_command
from django.db import connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from .channels.worker import process_one
from .models import (Audit, CaseEvent, Channel, ChannelDelivery, ChannelInput, Conversation,
                     Message, Offer, Operation, Organization, Outbox, Profile)
from .recovery import abort_turn, expire_one
from .registry import turn_class
from .test_api import NOW, Lab, command
from .test_intake import General
from .workflow import Pending


class Reservations:
    @transaction.atomic
    def reserve(self, event_id=None):
        chat = Conversation.objects.select_for_update().get(pk=self.path.rsplit("/", 1)[1])
        data = command("message", text="Подскажите условия")
        if event_id:
            data["event_id"] = str(event_id)
        pending = turn_class(chat.version.config)(chat, None, data).run()
        self.assertIsInstance(pending, Pending)
        return chat

    def channel_input(self):
        channel = Channel.objects.create(tenant=self.org, provider="telegram", account="test",
                                         profile=Profile.objects.get(tenant=self.org, code="hotel"))
        return ChannelInput.objects.create(tenant=self.org, channel=channel, external_id="1",
                                           kind="text", sender="1", body="Здравствуйте",
                                           occurred_at=NOW - timedelta(days=2))

    def interrupted_channel(self):
        row = self.channel_input()
        # Simulate a process disappearing after phase one has committed.
        with patch.object(Pending, "resolve", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            process_one(self.org.slug, row.channel_id)
        row.refresh_from_db()
        self.assertEqual(row.state, "processing")
        return row


@override_settings(AXON_FIXTURES=True)
class RecoveryTests(Reservations, General, TestCase):
    def test_expiry_boundary_and_local_notice(self):
        chat = self.reserve()
        pending_id = chat.pending_input
        self.now.return_value = NOW + timedelta(seconds=60, microseconds=-1)
        self.assertFalse(expire_one("lab"))
        self.now.return_value = NOW + timedelta(seconds=60)
        self.assertTrue(expire_one("lab"))
        self.assertFalse(expire_one("lab"))
        self.assertIsNone(abort_turn(self.org, chat.pk, pending_id, "turn_failed"))
        chat.refresh_from_db()
        self.assertEqual((chat.mode, chat.epoch), ("waiting", 1))
        self.assertIsNone(chat.pending_input)
        self.assertIsNone(chat.pending_since)
        event = CaseEvent.objects.get(case=chat.case, kind="handoff")
        self.assertEqual(event.payload, {"reason": "interpretation_timeout"})
        self.assertEqual(event.recorded_at, self.now.return_value)
        payload = Audit.objects.get(topic="case.command", payload__recovery__isnull=False).payload
        self.assertEqual(payload["recovery"]["pending_id"], str(pending_id))
        self.assertNotEqual(payload["event"], str(pending_id))
        self.assertEqual(Outbox.objects.get(conversation=chat, topic="case.changed").payload["event"],
                         payload["event"])
        history = self.guest.get(self.path).json()["messages"]
        self.assertEqual([m["author"] for m in history], ["client", "system"])
        self.assertFalse(Outbox.objects.filter(topic="assistant.send").exists())
        self.assertFalse(ChannelDelivery.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_rolled_back_failure_returns_local_status(self):
        with patch.object(Pending, "resolve", side_effect=RuntimeError("private error")):
            result = self.send(command("message", text="Добрый день"))
        self.assertEqual(result["mode"], "waiting")
        self.assertFalse(result["interpreting"])
        self.assertEqual(result["reason"], "turn_failed")
        self.assertEqual(result["notification"], Message.objects.get(author="system").body)
        self.assertNotIn("private error", str(result))
        self.assertNotIn("private error", str(Audit.objects.get(topic="case.command").payload))
        self.assertFalse(Offer.objects.exists())

    def test_late_recovery_cannot_override_staff_or_another_tenant(self):
        chat = self.reserve()
        other = Organization.objects.create(name="Other", slug="other")
        self.assertIsNone(abort_turn(other, chat.pk, chat.pending_input, "turn_failed"))
        self.assertIsNone(abort_turn(self.org, chat.pk, uuid4(), "turn_failed"))
        self.send(command("handoff"))
        self.send(command("take"), client=self.admin)
        self.now.return_value = NOW + timedelta(minutes=2)
        self.assertFalse(expire_one("lab"))
        self.assertIsNone(abort_turn(self.org, chat.pk, chat.pending_input, "turn_failed"))
        chat.refresh_from_db()
        self.assertEqual((chat.mode, chat.owner), ("human", self.actor))
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload, {"reason": "guest"})

    def test_channel_recovery_uses_server_time_and_rolls_back_as_a_unit(self):
        item = self.interrupted_channel()
        self.assertFalse(expire_one("lab"))
        self.now.return_value = NOW + timedelta(seconds=60)
        with patch.object(ChannelInput, "save", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            expire_one("lab")
        self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())
        self.assertFalse(Message.objects.filter(author="system").exists())
        self.assertEqual(item.thread.conversation.pending_input, item.pk)
        self.assertTrue(expire_one("lab"))
        item.refresh_from_db()
        self.assertEqual(item.state, "failed")
        self.assertEqual(Audit.objects.get(topic="case.command").payload["channel_input"], str(item.pk))
        self.assertFalse(ChannelDelivery.objects.exists())
        self.assertFalse(process_one("lab", item.channel_id))

    def test_failed_interpretation_releases_the_next_channel_input(self):
        item = self.channel_input()
        with patch.object(Pending, "resolve", side_effect=ValueError("private error")):
            self.assertTrue(process_one("lab", item.channel_id))
        item.refresh_from_db()
        self.assertEqual(item.state, "failed")
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload, {"reason": "turn_failed"})
        following = ChannelInput.objects.create(tenant=self.org, channel=item.channel, external_id="2",
                                                 kind="text", sender=item.sender, body="Нужна помощь")
        with patch.object(Pending, "resolve", side_effect=AssertionError("already handed off")):
            self.assertTrue(process_one("lab", item.channel_id))
        following.refresh_from_db()
        self.assertEqual((following.state, following.thread_id), ("done", item.thread_id))
        self.assertEqual(list(Message.objects.filter(conversation=item.thread.conversation)
                              .order_by("seq").values_list("author", flat=True)), ["client", "system", "client"])
        self.assertFalse(ChannelDelivery.objects.exists())

    def test_channel_result_arriving_after_expiry_is_ignored(self):
        item = self.channel_input()

        def late_result(pending):
            self.now.return_value = NOW + timedelta(seconds=62)
            self.assertTrue(expire_one("lab"))
            return pending.turn_id, None, "local_rules_v1"

        with patch.object(Pending, "resolve", late_result):
            self.assertTrue(process_one("lab", item.channel_id))
        item.refresh_from_db()
        self.assertEqual(item.state, "failed")
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)
        self.assertFalse(Message.objects.filter(author="assistant").exists())
        self.assertFalse(ChannelDelivery.objects.exists())

    def test_web_event_id_is_scoped_to_its_own_chat(self):
        item = self.interrupted_channel()
        web = self.reserve(item.pk)
        self.assertEqual(abort_turn(self.org, web.pk, str(item.pk), "turn_failed")["mode"], "waiting")
        item.refresh_from_db()
        self.assertEqual(item.state, "processing")
        self.assertEqual(item.thread.conversation.pending_input, item.pk)

    def test_bounded_command_on_two_other_profiles(self):
        for code in ("hotel", "sport"):
            self.open(code)
            self.reserve()
        self.now.return_value = NOW + timedelta(seconds=65)
        with self.assertRaises(CommandError):
            call_command("recover_pending", "lab", limit=0)
        for count in (1, 2):
            output = StringIO()
            call_command("recover_pending", "lab", limit=1, stdout=output)
            self.assertEqual(output.getvalue().strip(), "recovered 1")
            self.assertEqual(Conversation.objects.filter(mode="waiting").count(), count)
        self.assertFalse(expire_one("lab"))


@override_settings(AXON_FIXTURES=True)
class RecoveryRaces(Reservations, Lab, TransactionTestCase):
    def test_two_workers_consume_one_reservation(self):
        chat = self.reserve()
        self.now.return_value = NOW + timedelta(seconds=60)
        barrier = Barrier(2)

        def compete(sweep):
            try:
                barrier.wait(timeout=10)
                if sweep:
                    return expire_one("lab")
                return abort_turn(self.org, chat.pk, chat.pending_input, "turn_failed") is not None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(compete, [False, True])), [False, True])
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)
        self.assertEqual(Message.objects.filter(author="system").count(), 1)

    def test_busy_channel_does_not_block_the_next_chat(self):
        item = self.interrupted_channel()
        self.now.return_value = NOW + timedelta(seconds=1)
        web = self.reserve()
        self.now.return_value = NOW + timedelta(seconds=61)

        def sweep():
            try:
                return expire_one("lab")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
            ChannelInput.objects.select_for_update().get(pk=item.pk)
            self.assertTrue(pool.submit(sweep).result(timeout=10))
        web.refresh_from_db()
        self.assertEqual(web.mode, "waiting")
        item.refresh_from_db()
        self.assertEqual(item.state, "processing")
        self.assertTrue(expire_one("lab"))
