"""Reconcile uncertain private replies against synthetic evidence, without any network."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import connections
from django.test import Client, TestCase, TransactionTestCase

from .channels import transport
from .channels.worker import deliver_one, process_one
from .models import Audit, Channel, ChannelDelivery, ChannelInput, Message, Organization, Profile
from .test_api import BASE, NOW, command, post
from .test_intake import General
from .workflow import Pending


class Dispatch(General):
    def setUp(self):
        super().setUp()
        self.profile = Profile.objects.get(tenant=self.org, code="desk")
        self.channel = Channel.objects.create(tenant=self.org, provider="instagram", account="100",
                                              profile=self.profile)
        self.url = f"{BASE}/channels/{self.channel.pk}/deliveries"
        prefix = "AXON_CHANNEL_" + self.channel.pk.hex.upper() + "_"
        self.enterContext(patch.dict(os.environ, {prefix + "ALLOW_SEND": "1", prefix + "TOKEN": "local",
                                                   "AXON_MODEL_ORGS": ""}))
        self.sender = self.enterContext(patch.object(transport, "send", side_effect=transport.Unknown))
        self.operator, self.employee_actor = self.employee("operator")

    def receive(self, text):
        item = ChannelInput.objects.create(tenant=self.org, channel=self.channel, sender="200", body=text,
                                            kind="message", external_id=str(uuid4()), occurred_at=NOW)
        self.assertTrue(process_one("lab", self.channel.pk))
        item.refresh_from_db()
        self.path = f"{BASE}/chats/{item.thread.conversation_id}"

    def reply(self, text):
        self.send(command("reply", text=text), client=self.operator)
        return ChannelDelivery.objects.get(message__body=text)

    def block(self, *, employee=True):
        if employee:
            self.receive("Позовите менеджера")
            self.send(command("take"), client=self.operator)
            row = self.reply("Первый ответ")
        else:
            self.receive("Здравствуйте")
            row = ChannelDelivery.objects.get()
        self.assertTrue(deliver_one("lab", self.channel.pk))
        row.refresh_from_db()
        self.assertEqual(row.state, "unknown")
        self.review = f"{self.url}/{row.pk}/reconcile"
        return row

    def decision(self, outcome="failed"):
        snapshot = self.admin.get(self.review).json()["queue"]
        data = {"event_id": str(uuid4()), "outcome": outcome, "evidence_id": str(uuid4()),
                "queue_digest": snapshot["digest"], "cancel_employee": snapshot["employee_ids"]}
        if outcome == "sent":
            return {**data, "basis": "provider_receipt", "external_id": "outbound-verified-1"}
        return {**data, "basis": "provider_rejection"}


class DeliveryReview(Dispatch, TestCase):
    def test_automatic_receipt_cannot_overwrite_manual_receipt_identity(self):
        first = self.block()
        decision = self.decision("sent")
        self.assertEqual(post(self.admin, self.review, decision).status_code, 200)
        new = self.reply("Другое сообщение")
        self.sender.side_effect = None
        self.sender.return_value = decision["external_id"]
        self.assertTrue(deliver_one("lab", self.channel.pk))
        new.refresh_from_db()
        self.assertEqual((new.state, new.external_id), ("unknown", ""))
        self.assertEqual(ChannelDelivery.objects.get(external_id=decision["external_id"]).pk, first.pk)
        self.reply("Ждём проверки")
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.assertEqual(self.sender.call_count, 2)

    def test_explicit_confirmation_of_every_queued_employee_reply(self):
        old = self.block()
        second = self.reply("Второй ответ")
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.send(command("close"), 409, self.operator)
        first = self.decision("sent")
        self.assertEqual(first["cancel_employee"], [str(second.pk)])
        self.assertEqual(post(self.admin, self.review, first | {"cancel_employee": []}).status_code, 409)
        third = self.reply("Третий ответ")
        self.assertEqual(post(self.admin, self.review, first).status_code, 409)
        current = self.decision("sent")
        self.assertEqual(current["cancel_employee"], [str(second.pk), str(third.pk)])
        changed = current | {"queue_digest": first["queue_digest"]}
        self.assertEqual(post(self.admin, self.review, changed).status_code, 409)
        self.assertEqual(ChannelDelivery.objects.filter(state="queued").count(), 2)
        result = post(self.admin, self.review, current).json()
        self.assertEqual(result["delivery"]["state"], "sent")
        self.assertEqual(result["review"]["cancelled_employee"], 2)
        self.assertTrue(post(self.admin, self.review, current).json()["duplicate"])
        self.assertEqual(post(self.admin, self.review, current | {"event_id": str(uuid4())}).status_code, 409)
        self.assertEqual(post(self.admin, self.review, current | {"external_id": "different"}).status_code, 409)
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.sender.assert_called_once()
        old.refresh_from_db()
        self.assertEqual(old.external_id, "outbound-verified-1")
        rows = self.admin.get(self.url + "?state=cancelled").json()["deliveries"]
        self.assertEqual(len(rows), 2)
        for item in rows:
            self.assertEqual(item["review"]["reason"], "employee_cancel_confirmed")
            self.assertEqual(item["review"]["decision_delivery"], str(old.pk))
        history = self.operator.get(self.path).json()["messages"]
        self.assertEqual(history[-1]["author"], "system")
        self.assertIn("сверки", history[-1]["body"])
        self.send(command("close", expected_seq=history[-1]["seq"]), client=self.operator)

    def test_failed_outcome_cancels_stale_automatic_and_allows_new_message(self):
        old = self.block(employee=False)
        absent = self.decision()
        self.receive("Тема: Доставка")
        self.assertEqual(post(self.admin, self.review, absent).status_code, 409)
        decision = self.decision()
        self.assertEqual(decision["cancel_employee"], [])
        result = post(self.admin, self.review, decision).json()
        self.assertEqual(result["review"]["cancelled_automatic"], 1)
        self.assertEqual(result["delivery"]["state"], "failed")
        self.assertIsNone(result["delivery"]["external_id"])
        note = self.admin.get(self.url + "?state=cancelled").json()["deliveries"][0]["review"]
        self.assertEqual(note["reason"], "stale_automatic")
        detail = self.admin.get(self.review).json()
        self.assertTrue(detail["review"]["manual"])
        self.assertEqual(detail["review"]["delivery"], str(old.pk))
        self.assertEqual(detail["review"]["evidence_id"], decision["evidence_id"])
        self.assertIsNone(detail["queue"])
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.receive("Позовите менеджера")
        self.send(command("take"), client=self.operator)
        self.reply("Новый ответ")
        self.sender.side_effect = None
        self.sender.return_value = "new-id"
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.assertEqual(self.sender.call_count, 2)
        self.assertEqual(self.sender.call_args.kwargs["text"], "Новый ответ")

    def test_admin_only_and_tenant_channel_binding(self):
        row = self.block()
        data = self.decision()
        for client in (self.guest, self.operator):
            self.assertEqual(client.get(self.url).status_code, 403)
            self.assertEqual(client.get(self.review).status_code, 403)
            self.assertEqual(post(client, self.review, data).status_code, 403)
        other = Organization.objects.create(name="Elsewhere", slug="other")
        profile = Profile.objects.create(tenant=other, code="desk")
        for tenant, profile, account in [(other, profile, "101"), (self.org, self.profile, "102")]:
            foreign = Channel.objects.create(tenant=tenant, provider="instagram", account=account, profile=profile)
            wrong = self.review.replace(str(self.channel.pk), str(foreign.pk))
            self.assertEqual(post(self.admin, wrong, data).status_code, 404)
        listed = self.admin.get(self.url).json()["deliveries"]
        self.assertEqual([entry["id"] for entry in listed], [str(row.pk)])
        self.assertNotIn("Первый ответ", str(listed))
        self.assertNotIn("sender", str(listed))
        self.assertEqual(self.admin.get(self.url + "?state=other").status_code, 400)
        self.assertEqual(self.admin.get(self.url + "?offset=-1").status_code, 400)
        self.assertFalse(Audit.objects.filter(topic="channel.delivery_reconciled").exists())

    def test_evidence_format_receipt_binding_and_disabled_channel(self):
        row = self.block()
        data = self.decision("sent")
        for changes in ({"basis": "guess"}, {"evidence_id": "http://example.invalid"},
                        {"note": "free text"}, {"external_id": " "}, {"external_id": "https://example.invalid"},
                        {"event_id": "bad"}, {"outcome": "failed"}, {"cancel_employee": [None]}):
            with self.subTest(changes=changes):
                self.assertEqual(post(self.admin, self.review, data | changes).status_code, 400)
        prior = self.reply("Ответ с идентификатором")
        ChannelDelivery.objects.filter(pk=prior.pk).update(state="sent", external_id=data["external_id"])
        self.assertEqual(post(self.admin, self.review, data).json()["error"], "receipt_conflict")
        self.channel.enabled = False
        self.channel.save(update_fields=["enabled"])
        self.assertEqual(post(self.admin, self.review, data | {"external_id": "other-id"}).status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.state, "sent")
        self.sender.assert_called_once()

    def test_audit_failure_rolls_back_queue_and_review(self):
        row = self.block()
        queued = self.reply("Новый ответ")
        data = self.decision()
        before = Message.objects.count()
        with patch.object(Audit.objects, "create", side_effect=RuntimeError("audit")), self.assertRaises(RuntimeError):
            post(self.admin, self.review, data)
        row.refresh_from_db()
        queued.refresh_from_db()
        self.assertEqual((row.state, queued.state), ("unknown", "queued"))
        self.assertEqual(Message.objects.count(), before)
        self.assertFalse(Audit.objects.filter(topic="channel.delivery_cancelled").exists())

    def test_late_worker_cannot_overwrite_reconciliation(self):
        self.receive("Позовите менеджера")
        self.send(command("take"), client=self.operator)
        row = self.reply("Ответ")
        self.review = f"{self.url}/{row.pk}/reconcile"

        def delayed(**kwargs):
            self.now.return_value += timedelta(minutes=3)
            self.assertFalse(deliver_one("lab", self.channel.pk))
            self.assertEqual(post(self.admin, self.review, self.decision("sent")).status_code, 200)
            return "delayed-id"

        self.sender.side_effect = delayed
        self.assertTrue(deliver_one("lab", self.channel.pk))
        row.refresh_from_db()
        self.assertEqual(row.external_id, "outbound-verified-1")
        self.sender.assert_called_once()

    def test_stale_send_can_be_flagged_without_enabling_outbound(self):
        self.receive("Позовите менеджера")
        self.send(command("take"), client=self.operator)
        row = self.reply("Ответ")
        self.channel.enabled = False
        self.channel.save(update_fields=["enabled"])
        url = f"{self.url}/{row.pk}/mark-unknown"
        self.review = f"{self.url}/{row.pk}/reconcile"
        event = {"event_id": str(uuid4())}
        self.assertEqual(post(self.admin, url, event).status_code, 409)
        ChannelDelivery.objects.filter(pk=row.pk).update(state="sending")
        self.now.return_value = NOW + timedelta(minutes=2)
        self.assertEqual(post(self.admin, url, event).status_code, 409)
        self.now.return_value += timedelta(microseconds=1)
        self.assertEqual(post(self.operator, url, event).status_code, 403)
        self.assertEqual(post(self.admin, url, event).json()["delivery"]["state"], "unknown")
        self.assertTrue(post(self.admin, url, event).json()["duplicate"])
        self.assertEqual(Audit.objects.filter(topic="channel.send_expired").count(), 1)
        self.assertEqual(post(self.admin, self.review, self.decision()).status_code, 200)
        self.assertEqual(post(self.admin, url, event).json()["delivery"]["state"], "failed")
        self.sender.assert_not_called()


class DeliveryRaces(Dispatch, TransactionTestCase):
    def test_reconciliation_waits_for_reserved_reply_then_requires_a_fresh_snapshot(self):
        self.receive("Тема: Доставка")
        first = ChannelDelivery.objects.get()
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.review = f"{self.url}/{first.pk}/reconcile"
        stale = self.decision("sent")
        resolve = Pending.resolve

        def review():
            client = Client()
            client.cookies = self.admin.cookies.copy()
            try:
                return post(client, self.review, stale)
            finally:
                connections.close_all()

        def paused(pending):
            # Phase one is committed. Another connection can see the reservation,
            # but the second reply does not yet exist in the queue.
            with ThreadPoolExecutor(max_workers=1) as pool:
                result = pool.submit(review).result(timeout=10)
            self.assertEqual((result.status_code, result.json()["error"]), (409, "input_pending"))
            self.assertFalse(Audit.objects.filter(topic="channel.delivery_reconciled").exists())
            return resolve(pending)

        with patch.object(Pending, "resolve", paused):
            self.receive("Тема: Поставка")
        second = ChannelDelivery.objects.get(state="queued")
        self.assertEqual(second.message.body, first.message.body)
        result = post(self.admin, self.review, stale)
        self.assertEqual((result.status_code, result.json()["error"]), (409, "queue_changed"))
        self.assertFalse(deliver_one("lab", self.channel.pk))
        current = self.decision("sent")
        self.assertEqual(post(self.admin, self.review, current).status_code, 200)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.state, second.state), ("sent", "cancelled"))
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.sender.assert_called_once()

    def test_two_admins_one_conflicting_outcome(self):
        self.block()
        peer, _ = self.employee("second", "admin")
        barrier = Barrier(2)

        def decide(pair):
            admin, data = pair
            client = Client()
            client.cookies = admin.cookies.copy()
            try:
                barrier.wait(timeout=10)
                return post(client, self.review, data).status_code
            finally:
                connections.close_all()

        commands = [(self.admin, self.decision("sent")), (peer, self.decision("failed"))]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(decide, commands)), [200, 409])
        self.assertEqual(Audit.objects.filter(topic="channel.delivery_reconciled").count(), 1)
