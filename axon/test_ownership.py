"""Recover only abandoned, open human conversations. No provider or model calls."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import connections
from django.test import TestCase, TransactionTestCase

from .models import (Audit, Case, CaseEvent, Channel, ChannelDelivery, ChannelThread,
                     Membership, Message, Organization, Outbox, Profile)
from .test_api import Lab, command, post


class AbandonedChat(Lab):
    def setUp(self):
        super().setUp()
        self.staff, self.previous = self.employee("former")
        self.send(command("handoff"))
        self.send(command("take"), client=self.staff)
        self.toggle(self.previous, False)
        self.snapshot = self.admin.get(self.path).json()
        self.request = command("recover_owner", expected_owner=self.snapshot["owner"],
                               expected_epoch=self.snapshot["owner_epoch"])

    @staticmethod
    def toggle(actor, enabled):
        actor.enabled = enabled
        actor.save(update_fields=["enabled"])

    def queued_reply(self):
        self.toggle(self.previous, True)
        channel = Channel.objects.create(tenant=self.org, provider="telegram", account="100",
                                         profile=Profile.objects.get(tenant=self.org, code="hotel"))
        ChannelThread.objects.create(tenant=self.org, channel=channel, sender="200",
                                     conversation_id=self.snapshot["id"])
        self.send(command("reply", text="Первый ответ"), client=self.staff)
        self.toggle(self.previous, False)
        return ChannelDelivery.objects.get()


class OwnershipTests(AbandonedChat, TestCase):
    def test_recovery_keeps_human_mode_and_replay_preserves_new_messages(self):
        self.assertTrue(self.snapshot["owner_unavailable"])
        self.assertNotIn("owner_epoch", self.guest.get(self.path).json())
        before = CaseEvent.objects.count()
        result = self.send(self.request, client=self.admin)
        self.assertEqual((result["owner"], result["mode"], result["owner_epoch"]),
                         (str(self.actor.pk), "human", self.snapshot["owner_epoch"] + 1))
        self.assertFalse(result["owner_unavailable"])
        self.assertEqual(Case.objects.get().assignee_id, self.actor.pk)
        self.toggle(self.previous, True)
        self.send(command("reply", text="Просрочено"), 404, self.staff)
        self.send(command("reply", text="Я здесь"), client=self.admin)
        incoming = command("message", text="Новая деталь")
        with patch("axon.workflow.Pending.resolve", side_effect=AssertionError("model restarted")):
            self.assertEqual(self.send(incoming)["mode"], "human")
            self.assertTrue(self.send(incoming)["duplicate"])
        self.assertTrue(self.send(self.request, client=self.admin)["duplicate"])
        self.assertEqual(Message.objects.filter(author="client").count(), 1)
        self.assertEqual(Message.objects.get(author="employee").employee_id, self.actor.pk)
        self.assertFalse(Message.objects.filter(author="assistant").exists())
        self.assertEqual(CaseEvent.objects.count(), before)
        current = self.admin.get(self.path).json()
        for key in ("stage", "revision", "fields", "version", "reason"):
            self.assertEqual(current[key], self.snapshot[key])
        event = Audit.objects.get(topic="case.command", payload__action="recover_owner")
        self.assertEqual(event.actor_id, self.actor.pk)
        self.assertEqual(event.payload["previous_owner"], str(self.previous.pk))
        self.assertEqual(Outbox.objects.get(payload__action="recover_owner").payload, event.payload)

    def test_admin_only_and_scoped_to_own_organization(self):
        peer, _ = self.employee("peer")
        self.send(self.request, 403, self.guest)
        self.send(self.request, 403, peer)
        other = Organization.objects.create(slug="other", name="Other")
        other_path = self.path.replace("/lab/", "/other/")
        self.assertEqual(post(self.admin, other_path, self.request).status_code, 403)
        Membership.objects.create(tenant=other, user=self.actor.user, role="admin")
        self.assertEqual(post(self.admin, other_path, self.request).status_code, 404)
        for extra in ({"expected_epoch": True}, {"expected_owner": []}, {"owner": str(self.actor.pk)}):
            self.send(self.request | extra, 400, self.admin)
        self.assertEqual(Case.objects.get().assignee_id, self.previous.pk)

    def test_owner_must_be_unavailable_and_match_both_snapshot_values(self):
        self.toggle(self.previous, True)
        self.assertEqual(self.send(self.request, 409, self.admin)["error"], "owner_available")
        self.previous.user.is_active = False
        self.previous.user.save(update_fields=["is_active"])
        for extra in ({"expected_owner": str(uuid4())}, {"expected_epoch": 0}):
            self.assertEqual(self.send(self.request | extra, 409, self.admin)["error"], "stale_owner")
        self.send(self.request, client=self.admin)
        collision = self.request | {"expected_owner": str(self.actor.pk)}
        self.assertEqual(self.send(collision, 409, self.admin)["error"], "event_collision")
        self.open("sport")
        self.assertEqual(self.send(self.request, 409, self.admin)["error"], "not_human")
        self.send(command("handoff"))
        self.assertEqual(self.send(self.request, 409, self.admin)["error"], "not_human")

    def test_interrupted_client_event_without_outbox_keeps_its_identity(self):
        event = self.request["event_id"]
        Message.objects.create(tenant=self.org, conversation_id=self.snapshot["id"],
                               seq=self.snapshot["messages"][-1]["seq"] + 1,
                               author="client", event_id=event + "/client", body="Учебный пример")
        self.assertEqual(self.send(self.request, 409, self.admin)["error"], "event_collision")
        self.assertFalse(Outbox.objects.filter(payload__event=event).exists())
        self.assertEqual(Case.objects.get().assignee_id, self.previous.pk)

    def test_delivery_in_progress_or_unknown_blocks_recovery(self):
        delivery = self.queued_reply()
        for state in ("sending", "unknown"):
            delivery.state = state
            delivery.save(update_fields=["state"])
            self.assertEqual(self.send(self.request, 409, self.admin)["error"], "delivery_unresolved")
            delivery.refresh_from_db()
            self.assertEqual(delivery.state, state)
            self.assertEqual(Case.objects.get().assignee_id, self.previous.pk)

    def test_recovery_cancels_only_older_queued_replies_and_rolls_back_on_audit_failure(self):
        old = self.queued_reply()
        before = Message.objects.count()
        with patch.object(Audit.objects, "create", side_effect=ValueError("audit unavailable")):
            self.send(self.request, 400, self.admin)
        old.refresh_from_db()
        self.assertEqual(old.state, "queued")
        self.assertEqual(Case.objects.get().assignee_id, self.previous.pk)
        self.assertEqual(Message.objects.count(), before)
        self.assertEqual(self.send(self.request, client=self.admin)["cancelled"], 1)
        self.send(command("reply", text="Новый ответ"), client=self.admin)
        self.assertTrue(self.send(self.request, client=self.admin)["duplicate"])
        old.refresh_from_db()
        self.assertEqual(old.state, "cancelled")
        self.assertEqual(old.message.employee_id, self.previous.pk)
        self.assertEqual(ChannelDelivery.objects.get(state="queued").message.employee_id, self.actor.pk)

    def test_closed_thread_cannot_change_owner(self):
        self.queued_reply()
        seq = self.admin.get(self.path).json()["messages"][-1]["seq"]
        self.send(command("close", expected_seq=seq), client=self.admin)
        self.assertEqual(self.send(self.request, 409, self.admin)["error"], "thread_closed")
        self.assertEqual(Case.objects.get().assignee_id, self.previous.pk)


class OwnershipRace(AbandonedChat, TransactionTestCase):
    def test_only_one_of_two_administrators_recovers_the_chat(self):
        competitors = [(self.admin, self.actor), self.employee("second-admin", "admin")]
        start = Barrier(2)

        def claim(pair):
            client, actor = pair
            try:
                start.wait(timeout=10)
                reply = post(client, self.path, self.request | {"event_id": str(uuid4())})
                return reply.status_code, actor.pk, reply.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            winner, loser = sorted(pool.map(claim, competitors))
        self.assertEqual((winner[0], loser[0], loser[2]["error"]), (200, 409, "stale_owner"))
        case = Case.objects.get()
        self.assertEqual((case.assignee_id, case.conversation.owner_id), (winner[1], winner[1]))
        self.assertEqual(Audit.objects.filter(payload__action="recover_owner").count(), 1)
        self.assertEqual(Outbox.objects.filter(payload__action="recover_owner").count(), 1)
