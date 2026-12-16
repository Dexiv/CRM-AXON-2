"""3.1.2, 3.2.1, 3.2.3, 3.3.2. Concurrent intake, claims and recovery of one hotel turn."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hmac
import json
import os
from threading import Barrier, Event
from unittest.mock import patch

from django.db import connections, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from .channels.worker import process_one
from .core.proposal import Proposal
from .models import (Audit, CaseEvent, Channel, ChannelDelivery, ChannelInput, ChannelThread,
                     Conversation, Message, Operation, Outbox)
from .recovery import expire_one
from .test_api import Lab, command
from .test_channels import SECRET, ig


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class BurstRaces(Lab, TransactionTestCase):
    # Deliberately different from lexical ID order, all at the same provider timestamp.
    parts = (("z", "Здравствуйте"), ("a", "Нужен номер"), ("b", "2 взрослых"))
    text = "Здравствуйте\nНужен номер\n2 взрослых"

    def setUp(self):
        super().setUp()
        self.chat = Conversation.objects.get(pk=self.path.rsplit("/", 1)[1])
        self.channel = Channel.objects.create(tenant=self.org, provider="instagram", account="100",
                                              profile=self.chat.version.profile, collect_seconds=3)
        self.thread = ChannelThread.objects.create(tenant=self.org, channel=self.channel, sender="200",
                                                   conversation=self.chat)
        self.hook = reverse("channel_hook", args=[self.org.slug, self.channel.pk])
        self.timestamps = {}
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": "",
            f"AXON_CHANNEL_{self.channel.pk.hex.upper()}_SECRET": SECRET}))
        self.model = self.enterContext(patch("axon.channels.worker.diagnostics.resolve", side_effect=self.answer))

    @staticmethod
    def answer(pending, tenant):
        return pending.turn_id, Proposal("update", {"adults": 2}, "model_update", 1), "synthetic"

    def emit(self, parts, sender="200"):
        payload = ig(story=None)
        events = payload["entry"][0]["messaging"] = []
        for key, body in parts:
            event = ig(key, body, story=None, sender=sender)["entry"][0]["messaging"][0]
            # A webhook retry carries the original timestamp even if the worker clock advanced.
            event["timestamp"] = self.timestamps.setdefault(key, int(self.now.return_value.timestamp()) * 1000)
            events.append(event)
        body = json.dumps(payload).encode()
        signature = "sha256=" + hmac.digest(SECRET.encode(), body, "sha256").hex()
        return Client(enforce_csrf_checks=True).post(self.hook, body, content_type="application/json",
                                                     HTTP_X_HUB_SIGNATURE_256=signature).status_code

    def process(self):
        return process_one("lab", self.channel.pk)

    def race(self, *actions):
        barrier = Barrier(len(actions))

        def run(action):
            try:
                barrier.wait(timeout=15)
                return action()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            return list(pool.map(run, actions))

    def ready(self):
        self.assertEqual(self.emit(self.parts), 200)
        self.now.return_value += timedelta(seconds=3)

    def assert_group(self, state):
        rows = list(ChannelInput.objects.filter(channel=self.channel, external_id__in=[k for k, _ in self.parts])
                    .order_by("created_at", "arrival", "pk"))
        self.assertEqual(tuple((r.external_id, r.body) for r in rows), self.parts)
        head = rows[0].pk
        self.assertEqual([r.group_head_id for r in rows], [None, head, head])
        self.assertEqual({(r.thread_id, r.case_id, r.state) for r in rows},
                         {(self.thread.pk, self.chat.case.pk, state)})
        message = Message.objects.get(conversation=self.chat, author="client")
        self.assertEqual((message.event_id, message.body, message.case_number),
                         (f"{head}/client", self.text, self.chat.case.number))
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.pending_input, head if state == "processing" else None)
        self.assertFalse(Operation.objects.exists())
        return head

    def assert_failed(self, reason):
        head = self.assert_group("failed")
        self.assertEqual(self.chat.mode, "waiting")
        self.assertEqual(self.chat.case.fields, {})
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload["reason"], reason)
        recovery = Audit.objects.get(topic="case.command", payload__recovery__isnull=False).payload
        self.assertEqual(recovery["recovery"]["pending_id"], str(head))
        self.assertEqual(list(Message.objects.order_by("seq").values_list("author", flat=True)),
                         ["client", "system"])
        self.assertFalse(ChannelDelivery.objects.exists())
        self.assertFalse(self.process())

    def test_concurrent_duplicate_batch_then_two_workers_commit_once(self):
        def batch():
            return self.emit(self.parts)

        self.assertEqual(self.race(batch, batch), [200, 200])
        self.assertEqual(ChannelInput.objects.count(), 3)
        self.now.return_value += timedelta(seconds=3)
        self.assertCountEqual(self.race(self.process, self.process), [True, False])
        head = self.assert_group("done")
        self.model.assert_called_once()
        self.assertEqual(self.model.call_args.args[0].text, self.text)
        self.assertEqual(self.chat.case.fields, {"adults": 2})
        self.assertEqual(ChannelDelivery.objects.get().message.event_id, f"{head}/assistant")
        self.assertEqual(batch(), 200)
        self.now.return_value += timedelta(seconds=5)
        self.assertFalse(self.process())
        self.assertEqual(self.assert_group("done"), head)
        self.assertEqual(Message.objects.count(), 2)

    def test_collision_rolls_back_whole_callback_and_retry_does_not_restart_timer(self):
        self.assertEqual(self.emit(self.parts[:1]), 200)
        self.now.return_value += timedelta(seconds=1)
        self.assertEqual(self.emit(self.parts[1:] + (("z", "Подмена"),)), 409)
        self.assertEqual(ChannelInput.objects.count(), 1)
        self.assertEqual(self.emit(self.parts[1:]), 200)
        self.now.return_value += timedelta(seconds=3, microseconds=-1)
        self.assertEqual(self.emit(self.parts), 200)
        self.assertFalse(self.process())
        self.model.assert_not_called()
        self.assertFalse(Message.objects.exists())
        self.now.return_value += timedelta(microseconds=1)
        self.assertTrue(self.process())
        self.assert_group("done")

    def test_waiting_for_another_fragment_does_not_block_a_ready_peer(self):
        self.assertEqual(self.emit(self.parts[:1]), 200)
        self.assertEqual(self.emit((("other", "2 взрослых"),), sender="201"), 200)
        self.now.return_value += timedelta(seconds=2)
        self.assertEqual(self.emit(self.parts[1:]), 200)
        self.now.return_value += timedelta(seconds=1)
        self.assertTrue(self.process())
        other = ChannelInput.objects.get(external_id="other")
        self.assertEqual((other.state, other.group_head_id), ("done", None))
        self.assertNotEqual(other.thread_id, self.thread.pk)
        self.assertEqual(self.model.call_args.args[0].text, other.body)
        self.assertFalse(self.process())
        self.assertFalse(Message.objects.filter(conversation=self.chat).exists())
        self.now.return_value += timedelta(seconds=2)
        self.assertTrue(self.process())
        self.assert_group("done")
        self.assertEqual(self.model.call_count, 2)

    def while_interpreting(self, action):
        entered, release = Event(), Event()

        def delayed(pending, tenant):
            entered.set()
            self.assertTrue(release.wait(15))
            return self.answer(pending, tenant)

        def intervene():
            try:
                self.assertTrue(entered.wait(15))
                self.assert_group("processing")
                action()
            finally:
                release.set()

        self.model.side_effect = delayed
        self.assertEqual(self.race(self.process, intervene), [True, None])
        self.model.assert_called_once()
        self.model.side_effect = self.answer

    def test_new_arrival_and_retry_cannot_join_or_overtake_a_claimed_group(self):
        self.ready()
        correction = (("edit", "Исправьте, нас трое"),)

        def intervene():
            self.assertEqual(self.emit(self.parts + correction), 200)
            self.now.return_value += timedelta(seconds=3)
            self.assertFalse(self.process())
            self.assert_group("processing")

        self.while_interpreting(intervene)
        self.assert_group("done")
        later = ChannelInput.objects.get(external_id="edit")
        self.assertEqual((later.state, later.group_head_id), ("queued", None))
        self.model.side_effect = lambda pending, tenant: (
            pending.turn_id, Proposal("update", {"adults": 3}, "model_update", 1), "synthetic")
        self.assertTrue(self.process())
        self.assertEqual(self.model.call_args.args[0].text, later.body)
        later.refresh_from_db()
        self.assertEqual((later.state, later.group_head_id, later.case_id), ("done", None, self.chat.case.pk))
        self.assertEqual(self.chat.case.fields, {"adults": 3})
        self.assertEqual(list(Message.objects.filter(author="client").order_by("seq").values_list("body", flat=True)),
                         [self.text, later.body])

    def test_failed_answer_enqueue_rolls_back_fields_and_fails_every_fragment(self):
        self.ready()
        with patch("axon.channels.worker.enqueue", side_effect=RuntimeError("simulated write failure")):
            self.assertTrue(self.process())
        self.assert_failed("turn_failed")
        self.assertFalse(CaseEvent.objects.filter(kind="fields").exists())
        self.assertEqual(self.emit((("help", "Позовите сотрудника"),)), 200)
        self.assertTrue(self.process())
        self.assertEqual(Message.objects.order_by("seq").last().body, "Позовите сотрудника")
        self.model.assert_called_once()

    def test_crash_and_failed_recovery_leave_a_retryable_reservation(self):
        self.ready()
        self.model.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.process()
        self.model.side_effect = AssertionError("recovery must not call the model")
        self.assert_group("processing")
        self.now.return_value += timedelta(seconds=60)
        with patch.object(Outbox.objects, "create", side_effect=RuntimeError("simulated outage")):
            with self.assertRaises(RuntimeError):
                expire_one("lab")
        self.assert_group("processing")
        self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())
        self.assertTrue(expire_one("lab"))
        self.assertFalse(expire_one("lab"))
        self.assert_failed("interpretation_timeout")

    def test_busy_follower_skips_entire_group_until_lock_released(self):
        self.ready()
        self.model.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.process()
        self.model.side_effect = AssertionError("recovery must not call the model")
        self.now.return_value += timedelta(seconds=60)
        head = self.assert_group("processing")

        def sweep():
            try:
                return expire_one("lab")
            finally:
                connections.close_all()

        # Release the row before joining the pool even if a blocking UPDATE times out.
        with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
            ChannelInput.objects.select_for_update().get(group_head_id=head, external_id="b")
            self.assertFalse(pool.submit(sweep).result(timeout=10))
            self.assert_group("processing")
            self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())
            self.assertFalse(Message.objects.filter(author="system").exists())

        self.assertTrue(expire_one("lab"))
        self.assert_failed("interpretation_timeout")
        self.assertFalse(expire_one("lab"))
        self.model.assert_called_once()

    def test_competing_sweeps_and_takeover_ignore_late_success(self):
        self.ready()

        def intervene():
            self.now.return_value += timedelta(seconds=60)
            self.assertCountEqual(self.race(lambda: expire_one("lab"), lambda: expire_one("lab")), [True, False])
            self.assert_failed("interpretation_timeout")
            self.send(command("take"), client=self.admin)

        self.while_interpreting(intervene)
        self.assert_group("failed")
        self.assertEqual((self.chat.mode, self.chat.owner_id, self.chat.case.fields), ("human", self.actor.pk, {}))
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)
        self.assertFalse(Message.objects.filter(author="assistant").exists())
        self.assertFalse(ChannelDelivery.objects.exists())
        self.assertFalse(expire_one("lab"))
        self.assertFalse(self.process())

    def test_stale_worker_claim_never_reinterprets_individual_fragments(self):
        self.ready()
        self.model.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.process()
        self.model.side_effect = AssertionError("stale fragments must not call the model")
        self.now.return_value += timedelta(seconds=91)
        self.assertCountEqual(self.race(self.process, self.process), [True, False])
        state = ChannelInput.objects.get(external_id="z").state
        self.assertIn(state, ("done", "failed"))
        self.assert_group(state)
        self.assertEqual(self.chat.mode, "waiting")
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload["reason"], "interpretation_timeout")
        self.model.assert_called_once()
        self.assertFalse(ChannelDelivery.objects.exists())
        self.assertFalse(expire_one("lab"))
        self.assertFalse(self.process())
