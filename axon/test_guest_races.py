"""3.1.2, 3.2.1, 3.2.3, 3.3.2. One hotel input, two cases and competing signed replies."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hmac
import json
import os
import re
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from django.db import connections
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse

from .channels import transport
from .channels.worker import deliver_one, process_one
from .models import Audit, Case, Channel, ChannelDelivery, ChannelInput, ChannelThread, Message
from .test_api import BASE, Lab, post
from .test_channels import SECRET, ig


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=True)
class GuestRaces(Lab, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.first = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
        self.chat = self.first.conversation
        self.second = Case.objects.create(tenant=self.org, conversation=self.chat, number=2,
                                          stage=self.first.stage)
        self.channel = Channel.objects.create(tenant=self.org, provider="instagram", account="100",
                                              profile=self.chat.version.profile, guest_choices=True)
        self.thread = ChannelThread.objects.create(tenant=self.org, channel=self.channel, sender="200",
                                                   conversation=self.chat)
        prefix = f"AXON_CHANNEL_{self.channel.pk.hex.upper()}_"
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": "", prefix + "SECRET": SECRET, prefix + "ALLOW_SEND": "1",
            prefix + "TOKEN": "synthetic-only"}))
        self.sender = self.enterContext(patch.object(transport, "send", return_value="receipt"))
        self.hook = reverse("channel_hook", args=[self.org.slug, self.channel.pk])
        self.assertEqual(self.emit("original", "2 взрослых"), 200)
        with patch("axon.channels.choices.secrets") as codes:
            codes.choice.side_effect = iter("ABCDEF234567")
            self.assertTrue(self.process())
        self.item = ChannelInput.objects.get(external_id="original")
        self.assertEqual((self.item.state, self.item.case_id), ("review", None))
        self.menu = ChannelDelivery.objects.get(selection_for=self.item)
        self.assertEqual((self.menu.state, self.menu.message_id), ("queued", None))
        self.base = f"{BASE}/channels/{self.channel.pk}"
        self.url = f"{self.base}/inbox/{self.item.pk}/route"
        self.delivery_url = f"{self.base}/deliveries/{self.menu.pk}"
        self.request = dict(event_id=str(uuid4()), expected_seq=0, case_id=str(self.first.pk),
                            reason="Гость уточнил первую поездку")

    def emit(self, mid, text, reply=None, at=None):
        payload = ig(mid, text, story=None, reply=reply)
        payload["entry"][0]["messaging"][0]["timestamp"] = int((at or self.now.return_value).timestamp()) * 1000
        body = json.dumps(payload).encode()
        signature = "sha256=" + hmac.digest(SECRET.encode(), body, "sha256").hex()
        return Client(enforce_csrf_checks=True).post(self.hook, body, content_type="application/json",
                                                     HTTP_X_HUB_SIGNATURE_256=signature).status_code

    def route(self):
        client = Client()
        client.cookies.update(self.admin.cookies)
        return post(client, self.url, self.request)

    def process(self):
        return process_one(self.org.slug, self.channel.pk)

    def deliver(self):
        return deliver_one(self.org.slug, self.channel.pk)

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

    def codes(self, state="sent"):
        self.menu.refresh_from_db()
        self.assertEqual((self.menu.state, self.menu.external_id), (state, "receipt" if state == "sent" else ""))
        self.sender.assert_called_once()
        codes = re.findall(r"\bAX-[A-Z2-9]{6}\b", self.sender.call_args.kwargs["text"])
        self.assertEqual(len(codes), 2)
        self.assertNotEqual(*codes)
        self.now.return_value += timedelta(seconds=1)
        return codes

    def assert_decision(self, case, control=None):
        self.item.refresh_from_db()
        self.assertEqual((self.item.case_id, self.item.thread_id), (case.pk, self.thread.pk))
        audit = Audit.objects.get(topic__in=["channel.guest_routed", "channel.input_routed"],
                                  payload__input=str(self.item.pk))
        self.assertEqual(audit.payload["case"], str(case.pk))
        if control:
            self.assertEqual(audit.topic, "channel.guest_routed")
            self.assertEqual(audit.payload["delivery"], str(self.menu.pk))
            self.assertEqual(audit.payload["control"], str(control.pk))
        else:
            self.assertEqual((audit.topic, audit.actor_id), ("channel.input_routed", self.actor.pk))

    def finish(self, case, control=None):
        self.assert_decision(case, control)
        self.assertEqual(self.item.state, "queued")
        self.assertFalse(Message.objects.filter(conversation=self.chat).exists())
        self.assertCountEqual(self.race(self.process, self.process), [True, False])
        self.assertFalse(self.process())
        self.assert_decision(case, control)
        self.assertEqual(self.item.state, "done")
        saved = Message.objects.get(conversation=self.chat, author="client")
        self.assertEqual((saved.event_id, saved.body, saved.case_number),
                         (f"{self.item.pk}/client", "2 взрослых", case.number))
        other = self.second if case == self.first else self.first
        case.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((case.fields, other.fields), ({"adults": 2}, {}))

    def control(self, mid):
        row = ChannelInput.objects.get(external_id=mid)
        self.assertEqual((row.state, row.case_id), ("control", None))
        return row

    def test_two_dispatchers_duplicate_callback_and_replay_after_processing(self):
        self.assertCountEqual(self.race(self.deliver, self.deliver), [True, False])
        first, second = self.codes()

        def choose():
            return self.emit("pick", second, "receipt")

        self.assertEqual(self.race(choose, choose), [200, 200])
        control = self.control("pick")
        self.assertEqual(self.route().status_code, 409)
        self.finish(self.second, control)
        self.assertEqual(choose(), 200)
        self.assertEqual(self.emit("pick", first, "receipt"), 409)
        self.assertEqual(self.emit("late", first, "receipt"), 200)
        self.control("late")
        self.assertFalse(self.process())
        self.assert_decision(self.second, control)

    def test_different_control_events_cannot_replace_the_winner(self):
        self.assertTrue(self.deliver())
        first, second = self.codes()
        statuses = self.race(lambda: self.emit("a", first, "receipt"),
                             lambda: self.emit("b", second, "receipt"))
        self.assertEqual(statuses, [200, 200])
        a, b = self.control("a"), self.control("b")
        self.item.refresh_from_db()
        if self.item.case_id == self.first.pk:
            self.finish(self.first, a)
        else:
            self.finish(self.second, b)

    def test_same_external_id_with_different_codes_accepts_only_one_body(self):
        self.assertTrue(self.deliver())
        first, second = self.codes()
        statuses = self.race(lambda: self.emit("pick", first, "receipt"),
                             lambda: self.emit("pick", second, "receipt"))
        self.assertCountEqual(statuses, [200, 409])
        self.finish((self.first, self.second)[statuses.index(200)], self.control("pick"))

    def test_admin_and_guest_choose_different_cases(self):
        self.assertTrue(self.deliver())
        _, second = self.codes()
        admin, guest = self.race(self.route, lambda: self.emit("pick", second, "receipt"))
        self.assertEqual(guest, 200)
        control = self.control("pick")
        if admin.status_code == 200:
            self.assertTrue(self.route().json()["duplicate"])
            self.finish(self.first)
        else:
            self.assertEqual(admin.status_code, 409)
            self.finish(self.second, control)

    def test_admin_before_dispatch_cancels_the_menu(self):
        self.assertEqual(self.route().status_code, 200)
        self.assertFalse(self.deliver())
        self.sender.assert_not_called()
        self.menu.refresh_from_db()
        self.assertEqual(self.menu.state, "cancelled")
        self.finish(self.first)

    def while_sending(self, action, receipt="receipt"):
        sending, release = Event(), Event()

        def delayed_send(**kwargs):
            sending.set()
            self.assertTrue(release.wait(15))
            return receipt

        def during_send():
            try:
                self.assertTrue(sending.wait(15))
                action()
            finally:
                release.set()

        self.sender.side_effect = delayed_send
        self.assertEqual(self.race(self.deliver, during_send), [True, None])

    def test_admin_must_wait_for_dispatch_receipt(self):
        self.while_sending(lambda: self.assertEqual(self.route().status_code, 409))
        _, second = self.codes()
        self.assertEqual(self.route().status_code, 200)
        self.assertEqual(self.emit("late", second, "receipt"), 200)
        self.control("late")
        self.finish(self.first)

    def reconcile(self):
        url = self.delivery_url + "/reconcile"
        queue = self.admin.get(url).json()["queue"]
        self.assertEqual((queue["employee_ids"], queue["automatic_count"]), ([], 0))
        decision = dict(event_id=str(uuid4()), outcome="sent", evidence_id=str(uuid4()),
                        basis="provider_receipt", external_id="receipt",
                        queue_digest=queue["digest"], cancel_employee=[])
        self.assertEqual(post(self.admin, url, decision).status_code, 200)
        self.assertTrue(post(self.admin, url, decision).json()["duplicate"])
        self.assertIsNone(self.admin.get(url).json()["queue"])

    def test_reconciliation_rejects_old_replay_and_accepts_fresh_control(self):
        self.sender.side_effect = transport.Unknown
        self.assertTrue(self.deliver())
        first, second = self.codes("unknown")
        self.assertEqual(self.route().status_code, 409)
        self.assertFalse(self.deliver())
        early = self.now.return_value
        self.assertEqual(self.emit("early", first, "receipt", early), 200)
        control = self.control("early")
        deliveries = self.admin.get(self.base + "/deliveries").json()["deliveries"]
        row, = deliveries
        self.assertEqual((row["selection_for"], row["author"], row["state"]),
                         (str(self.item.pk), "routing", "unknown"))
        self.assertIsNone(row["message_id"])
        events = self.admin.get(self.base + "/inbox?state=control").json()["events"]
        event, = events
        self.assertEqual((event["id"], event["body"], event["refs"]), (str(control.pk), "", []))
        for code in (first, second):
            self.assertNotIn(code, str(deliveries) + str(events))
        self.now.return_value += timedelta(seconds=5)
        self.reconcile()
        self.assertEqual(self.admin.get(self.base + "/deliveries").json()["deliveries"], [])
        self.assertEqual(self.emit("early", first, "receipt", early), 200)
        self.assertEqual(self.emit("delayed", first, "receipt", early), 200)
        self.control("delayed")
        self.item.refresh_from_db()
        self.assertEqual((self.item.state, self.item.case_id), ("review", None))
        self.assertFalse(self.process())
        self.now.return_value += timedelta(seconds=1)
        self.assertEqual(self.emit("fresh", second, "receipt"), 200)
        self.finish(self.second, self.control("fresh"))
        self.sender.assert_called_once()

    def test_late_sender_cannot_overwrite_manual_receipt_or_refresh_lifetime(self):
        def recover():
            url = self.delivery_url + "/mark-unknown"
            body = dict(event_id=str(uuid4()))
            self.assertEqual(post(self.admin, url, body).status_code, 409)
            self.now.return_value += timedelta(minutes=3)
            self.assertEqual(post(self.admin, url, body).json()["delivery"]["state"], "unknown")
            self.assertTrue(post(self.admin, url, body).json()["duplicate"])
            self.reconcile()

        self.while_sending(recover, receipt="late-provider-result")
        _, second = self.codes()
        self.now.return_value = self.item.occurred_at + timedelta(minutes=10)
        self.assertEqual(self.emit("expired", second, "receipt"), 200)
        self.control("expired")
        self.assertEqual(self.route().status_code, 200)
        self.finish(self.first)

    def test_failed_audit_rolls_back_control_and_assignment_for_retry(self):
        self.assertTrue(self.deliver())
        _, second = self.codes()
        with patch.object(Audit.objects, "create", side_effect=ValueError("synthetic failure")):
            self.assertEqual(self.emit("pick", second, "receipt"), 400)
        self.item.refresh_from_db()
        self.assertEqual((self.item.state, self.item.case_id), ("review", None))
        self.assertFalse(ChannelInput.objects.filter(external_id="pick").exists())
        self.assertEqual(self.emit("pick", second, "receipt"), 200)
        self.finish(self.second, self.control("pick"))
