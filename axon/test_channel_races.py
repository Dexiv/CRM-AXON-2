"""3.1.1, 3.2.1, 3.2.3. Manual assignment of a queued message to a verified case."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, connections, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings

from .channels.worker import process_one
from .models import (Audit, Case, Channel, ChannelInput, ChannelThread, Membership,
                     Message, Organization)
from .test_api import BASE, command, post
from .test_intake import General


class ReviewLab(General):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": ""}))
        self.first = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
        self.chat = self.first.conversation
        self.second = Case.objects.create(tenant=self.org, conversation=self.chat, number=2,
                                          stage=self.first.stage)
        self.channel = Channel.objects.create(tenant=self.org, provider="instagram", account="100",
                                              profile=self.chat.version.profile)
        self.thread = ChannelThread.objects.create(tenant=self.org, channel=self.channel, sender="200",
                                                   conversation=self.chat)
        self.item = self.receive("Тема: Озеро")
        self.url = f"{BASE}/channels/{self.channel.pk}/inbox/{self.item.pk}/route"
        self.assertTrue(self.process())
        self.assert_waiting()

    def receive(self, text, sender="200"):
        self.now.return_value += timedelta(seconds=1)
        return ChannelInput.objects.create(tenant=self.org, channel=self.channel, sender=sender,
                                           external_id=str(uuid4()), body=text, kind="message",
                                           occurred_at=self.now.return_value)

    def process(self):
        return process_one(self.org.slug, self.channel.pk)

    def request(self, case=None, **changes):
        return {"event_id": str(uuid4()), "reason": "Гость уточнил номер заявки",
                "case_id": str((case or self.second).pk), "expected_seq": 0, **changes}

    def assert_waiting(self):
        self.item.refresh_from_db()
        self.assertEqual((self.item.thread_id, self.item.state, self.item.case_id),
                         (self.thread.pk, "review", None))
        self.assertFalse(Message.objects.filter(conversation=self.chat, event_id=f"{self.item.pk}/client").exists())

    def assert_bound(self, case, state):
        self.item.refresh_from_db()
        self.assertEqual((self.item.thread_id, self.item.state, self.item.case_id),
                         (self.thread.pk, state, case.pk))
        if state == "done":
            saved = Message.objects.get(conversation=self.chat, event_id=f"{self.item.pk}/client")
            self.assertEqual((saved.case_number, saved.author, saved.body), (case.number, "client", self.item.body))


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=True)
class RouteContract(ReviewLab, TestCase):
    def test_review_pauses_only_this_peer_and_keeps_the_original_order(self):
        waiting = self.receive("Уточнение")
        other = self.receive("Тема: Спорт", sender="201")
        self.assertTrue(self.process())
        other.refresh_from_db()
        self.assertEqual(other.state, "done")
        self.assertNotEqual(other.thread_id, self.thread.pk)
        self.assertFalse(self.process())
        self.assert_waiting()
        waiting.refresh_from_db()
        self.assertEqual((waiting.state, waiting.case_id, waiting.thread_id), ("queued", None, None))
        request = self.request()
        self.assertEqual(post(self.admin, self.url, request).status_code, 409)
        review = self.admin.get(f"{BASE}/channels/{self.channel.pk}/review").json()["groups"][0]
        request["expected_queue"] = review["expected_queue"]
        result = post(self.admin, self.url, request)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json()["case_id"], str(self.second.pk))
        self.assert_bound(self.second, "queued")
        self.assertTrue(self.process())
        self.assert_bound(self.second, "done")
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual(self.first.fields, {})
        self.assertEqual(self.second.fields, {"subject": "Озеро"})
        self.assertTrue(self.process())
        waiting.refresh_from_db()
        self.assertEqual((waiting.state, waiting.case_id), ("review", None))
        replay = post(self.admin, self.url, request)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertTrue(replay.json()["duplicate"])
        self.assertFalse(self.process())
        self.assert_bound(self.second, "done")

    def test_close_blocked_in_review_and_after_assignment_until_processing(self):
        closing = command("close", expected_seq=0)
        self.send(closing, 409, self.admin)
        self.assert_waiting()
        self.assertEqual(post(self.admin, self.url, self.request()).status_code, 200)
        self.send(closing, 409, self.admin)
        self.thread.refresh_from_db()
        self.assertIsNone(self.thread.closed_at)
        self.assert_bound(self.second, "queued")

    def test_expected_seq_covers_sibling_messages_and_rejects_boolean(self):
        request = self.request()
        Message.objects.create(tenant=self.org, conversation=self.chat, case_number=self.first.number,
                               author="system", event_id="earlier/system", seq=1, body="Первое обращение")
        self.assertEqual(post(self.admin, self.url, request).status_code, 409)
        self.assertEqual(post(self.admin, self.url, request | {"expected_seq": True}).status_code, 400)
        self.assert_waiting()
        self.assertEqual(post(self.admin, self.url, request | {"expected_seq": 1}).status_code, 200)
        self.assert_bound(self.second, "queued")

    def test_unauthorized_actor_account_and_case_never_bind(self):
        request = self.request()
        employee, _ = self.employee("operator")
        for client in (employee, self.guest):
            self.assertEqual(post(client, self.url, request).status_code, 403)
        stranger = Organization.objects.create(slug="other", name="Other")
        Membership.objects.create(tenant=stranger, user=self.actor.user, role="admin")
        foreign_url = self.url.replace("/lab/", "/other/")
        self.assertEqual(post(self.admin, foreign_url, request).status_code, 404)
        channel = Channel.objects.create(tenant=self.org, provider="instagram", account="101",
                                         profile=self.chat.version.profile)
        wrong = self.url.replace(str(self.channel.pk), str(channel.pk))
        self.assertEqual(post(self.admin, wrong, request).status_code, 404)
        unrelated = Case.objects.exclude(conversation=self.chat).get()
        self.assertIn(post(self.admin, self.url, self.request(unrelated)).status_code, (404, 409))
        self.assertEqual(post(self.admin, self.url, self.request(reason="   ")).status_code, 400)
        self.assert_waiting()

    def test_database_forbids_wrong_chat_reassignment_and_unbinding(self):
        unrelated = Case.objects.exclude(conversation=self.chat).get()
        row = ChannelInput.objects.filter(pk=self.item.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.update(state="queued", case=unrelated)
        self.assert_waiting()
        request = self.request()
        self.assertEqual(post(self.admin, self.url, request).status_code, 200)
        for destination in (self.first, unrelated, None):
            with self.subTest(target=destination), self.assertRaises(IntegrityError), transaction.atomic():
                row.update(case=destination)
        self.assert_bound(self.second, "queued")
        self.assertTrue(self.process())
        self.assert_bound(self.second, "done")
        with self.assertRaises(IntegrityError), transaction.atomic():
            row.update(case=self.first)
        self.assertEqual(post(self.admin, self.url, request | {"case_id": str(self.first.pk)}).status_code, 409)
        self.assertEqual(post(self.admin, self.url, self.request(self.first)).status_code, 409)
        self.assert_bound(self.second, "done")

    def test_audit_failure_rolls_back_assignment_and_retry_can_commit(self):
        request = self.request()
        with patch.object(Audit.objects, "create", side_effect=ValueError("synthetic failure")):
            self.assertEqual(post(self.admin, self.url, request).status_code, 400)
        self.assert_waiting()
        result = post(self.admin, self.url, request)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertFalse(result.json().get("duplicate"))
        self.assert_bound(self.second, "queued")


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=True)
class RouteRaces(ReviewLab, TransactionTestCase):
    def race(self, *requests):
        barrier = Barrier(len(requests))

        def submit(body):
            try:
                client = Client()
                client.cookies.update(self.admin.cookies)
                barrier.wait(timeout=15)
                response = post(client, self.url, body)
                return response.status_code, response.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(requests)) as pool:
            return list(pool.map(submit, requests))

    def test_concurrent_duplicate_assigns_and_processes_once(self):
        request = self.request()
        results = self.race(request, request)
        self.assertEqual([status for status, _ in results], [200, 200])
        self.assertEqual(sum(bool(row.get("duplicate")) for _, row in results), 1)
        self.assertEqual({row["case_id"] for _, row in results}, {str(self.second.pk)})
        self.assert_bound(self.second, "queued")
        self.assertTrue(self.process())
        self.assertFalse(self.process())
        self.assert_bound(self.second, "done")

    def test_concurrent_different_targets_keep_the_first_decision(self):
        requests = [self.request(case) for case in (self.first, self.second)]
        results = self.race(*requests)
        self.assertCountEqual([code for code, _ in results], [200, 409])
        winner = next(index for index, (code, _) in enumerate(results) if code == 200)
        case = (self.first, self.second)[winner]
        self.assertEqual(results[winner][1]["case_id"], str(case.pk))
        self.assert_bound(case, "queued")
        repeated = post(self.admin, self.url, requests[winner])
        self.assertTrue(repeated.json()["duplicate"])
        self.assertTrue(self.process())
        self.assertFalse(self.process())
        self.assert_bound(case, "done")

    def test_concurrent_event_collision_cannot_retarget_one_input(self):
        request = self.request()
        results = self.race(request, request | {"case_id": str(self.first.pk)})
        self.assertCountEqual([code for code, _ in results], [200, 409])
        winner = next(row for status, row in results if status == 200)
        case = Case.objects.get(pk=winner["case_id"])
        self.assert_bound(case, "queued")
        self.assertTrue(self.process())
        self.assert_bound(case, "done")
