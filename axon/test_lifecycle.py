"""Terminal channel sessions and fresh cases for returning peers, without provider traffic."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from threading import Barrier
from unittest.mock import patch

from django.db import IntegrityError, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from . import studio
from .channels.context import resolve
from .channels.lifecycle import close_thread
from .channels.worker import process_one
from .lab import assistant
from .core.common import Conflict
from .models import (Audit, CaseEvent, Channel, ChannelDelivery, ChannelInput, ChannelSource,
                     ChannelThread, Message, Outbox)
from .test_api import BASE, NOW, Lab, command
from .workflow import Pending


class Sessions(Lab):
    @transaction.atomic
    def setUp(self):
        super().setUp()
        local = patch.dict(os.environ, {"AXON_MODEL_ORGS": ""})
        local.start()
        self.addCleanup(local.stop)
        studio.change(self.org, self.actor, "main", {"action": "create", "template": "general", "revision": 0})
        profile = studio.change(self.org, self.actor, "main", {"action": "publish", "revision": 1})
        self.channel = Channel.objects.create(tenant=self.org, provider="instagram", account="100", profile=profile)
        ChannelSource.objects.create(tenant=self.org, channel=self.channel, kind="story",
                                     key="300", summary="Экскурсия", approved_by=self.actor)

    def receive(self, key, text="Здравствуйте", refs=(), at=None):
        return ChannelInput.objects.create(tenant=self.org, channel=self.channel, external_id=key, sender="200",
                                           kind="message", body=text, refs=list(refs),
                                           occurred_at=at or self.now.return_value)

    def process(self, item):
        self.assertTrue(process_one(self.org.slug, self.channel.pk))
        item.refresh_from_db()
        self.assertEqual(item.state, "done")
        self.path = f"{BASE}/chats/{item.thread.conversation_id}"
        return item.thread

    def last_seen(self):
        return self.admin.get(self.path).json()["messages"][-1]["seq"]


@override_settings(AXON_FIXTURES=True)
class LifecycleTests(Sessions, TestCase):
    def test_return_starts_fresh_on_active_profile_without_inherited_story(self):
        first = self.process(self.receive("m1", "Тема: Озеро", [{"kind": "story", "key": "300"}]))
        old = first.conversation
        self.assertEqual(old.case.fields, {"subject": "Озеро"})
        old_revision = old.case.revision
        close = command("close", expected_seq=self.last_seen())
        self.now.return_value = NOW + timedelta(seconds=10)
        result = self.send(close, client=self.admin)
        self.assertTrue(result["closed_at"])
        self.assertTrue(self.send(close, client=self.admin)["duplicate"])
        self.send(command("close"), 409, self.admin)
        self.send(command("take"), 409, self.admin)
        old_path = self.path
        self.assertEqual(self.admin.get(old_path).json()["closed_at"], result["closed_at"])
        self.assertFalse(any(c["chat_id"] == str(old.pk) for c in self.admin.get(BASE + "/cases").json()["cases"]))
        self.assertEqual(self.admin.get(BASE + "/cases?closed=1").json()["cases"][0]["chat_id"], str(old.pk))
        self.assertEqual(Audit.objects.get(payload__action="close").actor, self.actor)
        self.assertEqual(Outbox.objects.filter(payload__action="close").count(), 1)
        self.assertEqual(ChannelDelivery.objects.get(thread=first).state, "cancelled")
        studio.change(self.org, self.actor, "main", {"action": "publish", "revision": 2})
        self.now.return_value += timedelta(seconds=1)
        incoming = self.receive("m2")
        self.assertEqual(resolve(incoming), {})
        with patch.object(assistant, "local_provider", wraps=assistant.local_provider) as model:
            second = self.process(incoming)
        self.assertNotIn("origin", model.call_args.args[0])
        chat = second.conversation
        self.assertNotEqual(first.pk, second.pk)
        self.assertNotEqual(old.pk, chat.pk)
        self.assertNotEqual(old.case.pk, chat.case.pk)
        self.assertEqual(old.customer_id, chat.customer_id)
        self.assertEqual((old.version.number, chat.version.number), (1, 2))
        self.assertEqual(chat.case.fields, {})
        self.assertEqual(chat.mode, "auto")
        self.assertFalse(CaseEvent.objects.filter(case=chat.case, kind="consent").exists())
        old.case.refresh_from_db()
        self.assertEqual(old.case.revision, old_revision)
        self.assertEqual(old.case.fields, {"subject": "Озеро"})
        self.assertTrue(self.admin.get(old_path).json()["closed_at"])
        self.assertEqual(ChannelThread.objects.filter(closed_at__isnull=True).count(), 1)

    def test_only_assignee_or_admin_and_no_reply_after_close(self):
        self.send(command("close"), 403)
        self.send(command("close"), 404, self.admin)  # web chat
        thread = self.process(self.receive("m1", "Позовите менеджера"))
        owner, actor = self.employee("owner")
        peer, _ = self.employee("peer")
        self.send(command("take"), client=owner)
        self.send(command("close"), 404, peer)
        reply = command("reply", text="Добрый день")
        self.send(reply, client=owner)
        self.send({"action": "close", "event_id": reply["event_id"]}, 409, owner)
        self.send(command("close", expected_seq=self.last_seen()), client=owner)
        self.assertTrue(self.send(reply, client=owner)["duplicate"])
        self.send({**reply, "text": "Изменённый ответ"}, 409, owner)
        self.send(command("reply", text="Запоздалый ответ"), 409, owner)
        thread.refresh_from_db()
        self.assertEqual(thread.closed_by, actor)
        self.assertEqual(ChannelDelivery.objects.get(thread=thread).state, "cancelled")
        self.assertEqual(Message.objects.filter(conversation=thread.conversation, author="employee").count(), 1)

    def test_open_inputs_and_uncertain_delivery_block_closure(self):
        thread = self.process(self.receive("m1"))
        incoming = self.receive("m2")
        self.assertEqual(self.send(command("close"), 409, self.admin)["error"], "input_pending")
        self.process(incoming)
        item = ChannelDelivery.objects.filter(thread=thread).first()
        for state in ("sending", "unknown"):
            item.state = state
            item.save(update_fields=["state"])
            self.assertEqual(self.send(command("close"), 409, self.admin)["error"], "delivery_unresolved")
        self.assertFalse(Audit.objects.filter(payload__action="close").exists())
        self.assertIsNone(ChannelThread.objects.get().closed_at)

    def test_close_from_a_stale_screen_cannot_hide_a_new_guest_message(self):
        self.process(self.receive("m1", "Позовите менеджера"))
        self.send(command("take"), client=self.admin)
        snapshot = self.admin.get(self.path).json()
        closing = command("close", expected_seq=snapshot["messages"][-1]["seq"])
        self.process(self.receive("m2", "Дополнение"))
        self.send(command("close"), 400, self.admin)
        self.assertEqual(self.send(closing, 409, self.admin)["error"], "stale_history")
        self.send(command("close", expected_seq=True), 400, self.admin)
        refreshed = self.admin.get(self.path).json()
        self.assertEqual(refreshed["revision"], snapshot["revision"])
        closing["expected_seq"] = refreshed["messages"][-1]["seq"]
        self.assertTrue(self.send(closing, client=self.admin)["closed_at"])
        self.assertTrue(self.send(closing, client=self.admin)["duplicate"])

    def test_delayed_message_or_quote_from_closed_history_never_reaches_model(self):
        first = self.process(self.receive("m1", "Тема: Озеро", [{"kind": "story", "key": "300"}]))
        ChannelDelivery.objects.filter(thread=first).update(state="sent", external_id="receipt")
        for index, ref in enumerate(("m1", "receipt", None), 2):
            self.now.return_value += timedelta(seconds=10)
            self.send(command("close", expected_seq=self.last_seen()), client=self.admin)
            self.now.return_value += timedelta(seconds=10)
            refs = [{"kind": "message", "key": ref}] if ref else []
            item = self.receive(f"m{index}", "Да", refs, at=None if ref else NOW)
            self.assertNotIn("summary", resolve(item))
            with patch.object(Pending, "resolve", side_effect=AssertionError("closed history")):
                thread = self.process(item)
            self.assertEqual(thread.conversation.mode, "waiting")
            self.assertEqual(thread.conversation.case.fields, {})
            self.assertEqual(CaseEvent.objects.get(case=thread.conversation.case, kind="handoff").payload,
                             {"reason": "previous_thread"})
            self.assertFalse(ChannelDelivery.objects.filter(thread=thread).exists())

    def test_database_rejects_identity_changes_reopening_and_invalid_closer(self):
        thread = self.process(self.receive("m1"))
        _, stranger = self.employee("stranger")
        row = ChannelThread.objects.filter(pk=thread.pk)
        for changes in ({"sender": "other"}, {"closed_at": NOW}, {"closed_at": NOW, "closed_by": stranger},
                        {"closed_at": NOW - timedelta(seconds=1), "closed_by": self.actor}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                row.update(**changes)
        self.send(command("close", expected_seq=self.last_seen()), client=self.admin)
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.update(closed_at=None, closed_by=None)
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.update(closed_at=NOW + timedelta(minutes=1))


@override_settings(AXON_FIXTURES=True)
class LifecycleRaces(Sessions, TransactionTestCase):
    def test_two_closers_and_two_workers(self):
        old = self.process(self.receive("m1"))
        seen = self.last_seen()
        start = Barrier(2)

        def compete(closing):
            try:
                start.wait(timeout=10)
                if closing:
                    try:
                        close_thread(self.org, old.conversation_id, self.actor, command("close", expected_seq=seen))
                    except Conflict as error:
                        self.assertEqual(str(error), "thread_closed")
                        return False
                    return True
                return process_one(self.org.slug, self.channel.pk)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(compete, (True, True))), [False, True])
            self.assertEqual(Audit.objects.filter(payload__action="close").count(), 1)
            self.receive("m2")
            self.receive("m3")
            list(pool.map(compete, (False, False)))
        # A second claim may have observed the first model still running.
        process_one(self.org.slug, self.channel.pk)
        self.assertFalse(process_one(self.org.slug, self.channel.pk))
        new = ChannelThread.objects.get(closed_at__isnull=True)
        self.assertEqual(ChannelInput.objects.filter(thread=new, state="done").count(), 2)
        self.assertEqual(old.conversation.customer_id, new.conversation.customer_id)
        self.assertEqual(ChannelThread.objects.count(), 2)
