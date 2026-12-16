"""3.1.1–2, 3.2.1, 3.2.3, 3.2.5, 3.3.2. Review the whole peer queue before acting."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase, override_settings

from .channels import transport
from .channels.review import pending_rows, queue_digest
from .channels.worker import deliver_one, process_one
from .models import (Audit, Case, CaseEvent, ChannelDelivery, ChannelInput, Membership, Message,
                     Organization, Outbox)
from .test_api import Lab, command, post
from .test_channel_cases import ChannelCaseSetup
from .test_channels import ig


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ReviewQueue(ChannelCaseSetup, Lab, TestCase):
    def setUp(self):
        super().setUp()
        settings = post(self.admin, self.url, {"enabled": True, "guest_choices": True})
        self.assertEqual(settings.status_code, 200)
        self.split()
        self.model.reset_mock()
        self.sender.reset_mock()
        self.item = self.enqueue("held", "2027", None)
        self.process()
        self.item.refresh_from_db()
        self.menu = ChannelDelivery.objects.get(selection_for=self.item)
        self.review_url = self.url + "/review"
        self.target = f"{self.url}/inbox/{self.item.pk}"

    def group(self, **params):
        response = self.admin.get(self.review_url, params)
        self.assertEqual(response.status_code, 200, response.content)
        group, = response.json()["groups"]
        return group

    def decision(self, case=None):
        group = self.group()
        return dict(event_id=str(uuid4()), expected_seq=group["expected_seq"],
                    expected_queue=group["expected_queue"], reason="Нужно уточнение",
                    case_id=str((case or self.second).pk))

    def handoff(self, data, status=200):
        response = post(self.admin, self.target + "/handoff", data)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def test_private_tail_with_evidence_excludes_controls_and_other_peers(self):
        self.deliver("prompt")
        code = next(iter(self.menu.selection["codes"]))
        self.enqueue("no-quote", code, None)
        self.emit(ig("unrelated", "Чужой диалог", None, sender="777"))
        ChannelInput.objects.create(tenant=self.org, channel=self.channel, public=True, state="done",
                                    sender=self.item.sender, external_id="public", body="Публично", kind="comment")
        correction = self.enqueue("correction", "Нет, в феврале")
        help_request = self.enqueue("help", "Позовите администратора", None, "prompt")
        group = self.group()
        self.assertEqual((group["chat_id"], group["thread_id"]), (str(self.chat.pk), str(self.item.thread_id)))
        self.assertEqual((group["mode"], group["owner"], group["expected_seq"]), ("auto", None, 2))
        self.assertEqual(group["input"]["guest_choice"]["delivery_state"], "sent")
        self.assertEqual(group["input"]["body"], "2027")
        self.assertEqual(group["pending_count"], 2)
        self.assertEqual([i["id"] for i in group["pending"]], [str(correction.pk), str(help_request.pk)])
        self.assertEqual(group["pending"][0]["refs"][0]["approved_summary"], "Вторая поездка")
        self.assertTrue(group["pending"][1]["created_at"])
        self.assertEqual(group["expected_queue"], queue_digest(self.item))
        self.assertEqual(list(pending_rows(self.item)), [correction, help_request])
        for private in ("sender", "external_id", code, "Чужой диалог", "Публично"):
            self.assertNotIn(private, str(group))
        self.assertFalse(self.admin.get(self.review_url, {"offset": 1}).json()["groups"])
        self.model.assert_not_called()

    def test_ordered_batch_paging_and_stale_decisions_beyond_the_page(self):
        batch = ig("n0", "0", None)
        for n in range(1, 21):
            batch["entry"][0]["messaging"].extend(ig(f"n{n}", str(n), None)["entry"][0]["messaging"])
        self.emit(batch)
        page = self.group()
        self.assertEqual(page["pending_count"], 21)
        self.assertEqual([i["body"] for i in page["pending"]], [str(n) for n in range(20)])
        last = self.group(input_id=str(self.item.pk), pending_offset=page["next_pending_offset"])
        self.assertEqual([i["body"] for i in last["pending"]], ["20"])
        self.assertIsNone(last["next_pending_offset"])
        self.assertEqual(page["expected_queue"], last["expected_queue"])
        decision = self.decision()
        self.enqueue("late", "Передумал", None)
        self.assertEqual(self.handoff(decision, 409)["error"], "queue_changed")
        self.assertEqual(post(self.admin, self.target + "/route", decision).status_code, 409)
        del decision["expected_queue"]
        self.assertEqual(post(self.admin, self.target + "/route", decision).status_code, 409)
        self.assertEqual(self.group()["mode"], "auto")
        self.assertFalse(process_one("lab", self.channel.pk))
        self.model.assert_not_called()

    def test_same_batch_choice_and_correction_always_leave_one_review_signal_for_followup(self):
        self.deliver("prompt")
        code = next(iter(self.menu.selection["codes"]))
        self.now.return_value += timedelta(seconds=5)
        batch = ig("choice", code, None, reply="prompt")
        messages = batch["entry"][0]["messaging"]
        messages.extend(ig("correction", "Уточнение", None)["entry"][0]["messaging"])
        for event in messages:
            event["timestamp"] = int(self.now.return_value.timestamp()) * 1000
        stale = self.decision()
        self.emit(batch)
        self.emit(batch)
        signals = Outbox.objects.filter(topic="channel.review_needed", state="queued", conversation=self.chat)
        follow = signals.get(payload__reason="continuation")
        self.assertNotIn(code, str(follow.payload))
        self.assertNotIn("Уточнение", str(follow.payload))
        self.assertEqual(follow.payload["input"], str(self.item.pk))
        self.assertEqual(self.group()["pending_count"], 1)
        self.assertEqual(post(self.admin, self.target + "/route", stale).status_code, 409)
        self.enqueue("late", code, None, "prompt")
        self.assertFalse(process_one("lab", self.channel.pk))
        self.assertFalse(Audit.objects.filter(topic="channel.guest_routed").exists())
        self.handoff(self.decision())
        self.assertEqual(post(self.admin, self.target + "/route", self.decision()).status_code, 200)
        self.assertFalse(signals.exists())
        self.process()
        self.process()
        self.assertEqual(self.group()["input"]["body"], "Уточнение")
        self.assertTrue(signals.exists())
        self.model.assert_not_called()

    def test_contradictory_votes_in_one_envelope_do_not_spend_a_choice(self):
        self.deliver("prompt")
        self.now.return_value += timedelta(seconds=1)
        first, second = self.menu.selection["codes"]
        batch = ig("one", first, None, reply="prompt")
        messages = batch["entry"][0]["messaging"]
        messages.extend(ig("two", second, None, reply="prompt")["entry"][0]["messaging"])
        for event in messages:
            event["timestamp"] = int(self.now.return_value.timestamp()) * 1000
        self.emit(batch)
        self.assertEqual(ChannelInput.objects.filter(state="control").count(), 2)
        self.assertEqual(self.group()["pending_count"], 0)
        self.assertFalse(Audit.objects.filter(topic="channel.guest_routed").exists())
        self.model.assert_not_called()

    def test_auto_assignment_of_a_followup_cannot_repeat_the_same_prompt(self):
        self.deliver("prompt")
        self.enqueue("later", "Ещё вопрос", None)
        self.assertEqual(post(self.admin, self.target + "/route", self.decision()).status_code, 200)
        from .test_model_transport import answer, response
        self.model.return_value = response(answer("clarify", [], "check_in"))
        self.process()
        self.process()
        self.assertEqual(self.group()["input"]["body"], "Ещё вопрос")
        self.assertNotIn("guest_choice", self.group()["input"])
        self.assertEqual(ChannelDelivery.objects.filter(selection_for__isnull=False).count(), 1)

    def test_handoff_take_individual_routes_and_employee_dispatch(self):
        self.deliver("prompt")
        follow = self.enqueue("help", "Нужна помощь", None, "prompt")
        decision = self.decision()
        self.assertEqual(self.handoff(decision)["mode"], "waiting")
        self.assertTrue(self.handoff(decision)["duplicate"])
        self.assertEqual(self.handoff(dict(decision, reason="Изменение"), 409)["error"], "event_collision")
        self.assertEqual(self.group()["mode"], "waiting")
        self.assertEqual(CaseEvent.objects.filter(case__conversation=self.chat, kind="handoff").count(), 2)
        notice = Message.objects.get(conversation=self.chat, author="system")
        self.assertEqual(notice.case_number, self.second.number)
        self.assertFalse(Message.objects.filter(conversation=self.chat, body__in=[follow.body, self.item.body]).exists())
        self.assertFalse(ChannelInput.objects.filter(pk__in=[follow.pk, self.item.pk], case__isnull=False).exists())
        record = Audit.objects.get(topic="channel.review_handoff")
        self.assertEqual((record.actor_id, record.payload["reason"]), (self.actor.pk, decision["reason"]))
        self.assertEqual(notice.event_id, record.payload["handoff_event"] + "/system")
        self.assertNotIn(follow.body, str(record.payload))
        worker, owner = self.employee("operator")
        self.send(command("take", case_id=str(self.primary.pk)), client=worker)
        group = self.group()
        self.assertEqual((group["mode"], group["owner"]), ("human", str(owner.pk)))
        self.assertFalse(group["owner_unavailable"])
        self.assertEqual(self.chat.cases.filter(assignee=owner).count(), 2)
        detail = worker.get(self.path, {"case_id": str(self.primary.pk)}).json()
        self.assertEqual(detail["channel"]["pending"], {"total": 2, "review": 1})
        self.assertNotIn(follow.body, str(detail))
        early = command("reply", case_id=str(self.primary.pk), text="Устаревший ответ")
        self.assertEqual(self.send(early, 409, worker)["error"], "input_pending")
        self.assertFalse(Message.objects.filter(body=early["text"]).exists())
        self.assertEqual(self.handoff(self.decision(), 409)["error"], "already_transferred")
        self.assertEqual(self.send(command("close", expected_seq=group["expected_seq"]), 409, worker)["error"],
                         "input_pending")
        self.assertEqual(post(worker, self.target + "/route", self.decision()).status_code, 403)
        for item, case in ((self.item, self.primary), (follow, self.second)):
            route = f"{self.url}/inbox/{item.pk}/route"
            response = post(self.admin, route, self.decision(case))
            self.assertEqual(response.status_code, 200, response.content)
            self.process()
            item.refresh_from_db()
            self.assertEqual((item.state, item.case_id), ("done", case.pk))
            self.assertEqual(Message.objects.get(conversation=self.chat, body=item.body).case_number, case.number)
            if item == self.item:
                self.process()
                self.assertEqual(self.group()["input"]["id"], str(follow.pk))
        self.assertFalse(self.admin.get(self.review_url).json()["groups"])
        self.assertTrue(self.handoff(decision)["duplicate"])
        self.send(command("reply", case_id=str(self.second.pk), text="Чем вам помочь?"), client=worker)
        self.assertEqual(self.deliver("employee").message.employee_id, owner.pk)
        self.model.assert_not_called()

    def test_failed_admin_audit_rolls_back_shared_transition_and_prompt_cancellation(self):
        data = self.decision()
        create = Audit.objects.create

        def fail_admin_record(**kwargs):
            if kwargs["topic"] == "channel.review_handoff":
                raise ValueError("synthetic failure")
            return create(**kwargs)

        with patch.object(Audit.objects, "create", side_effect=fail_admin_record):
            self.handoff(data, 400)
        group = self.group()
        self.assertEqual((group["mode"], group["input"]["guest_choice"]["delivery_state"]), ("auto", "queued"))
        self.assertFalse(Message.objects.filter(conversation=self.chat, author="system").exists())
        self.assertFalse(CaseEvent.objects.filter(case__conversation=self.chat, kind="handoff").exists())
        self.assertFalse(Outbox.objects.filter(event_key=f"{self.chat.pk}/{data['event_id']}").exists())
        self.assertEqual(self.handoff(data)["mode"], "waiting")
        self.assertEqual(self.group()["input"]["guest_choice"]["delivery_state"], "cancelled")
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.sender.assert_not_called()

    def test_unknown_receipt_does_not_block_handoff_or_release_assignment(self):
        self.sender.side_effect = transport.Unknown
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.assertEqual(self.handoff(self.decision())["mode"], "waiting")
        self.assertEqual(self.group()["input"]["guest_choice"]["delivery_state"], "unknown")
        route = post(self.admin, self.target + "/route", self.decision())
        self.assertEqual((route.status_code, route.json()["error"]), (409, "delivery_unresolved"))
        self.assertFalse(deliver_one("lab", self.channel.pk))
        self.sender.assert_called_once()

    def test_handoff_invalidates_sent_code_and_recovery_keeps_review(self):
        self.deliver("prompt")
        self.handoff(self.decision())
        self.enqueue("vote", next(iter(self.menu.selection["codes"])), None, "prompt")
        self.assertEqual(self.group()["pending_count"], 0)
        worker, owner = self.employee("operator")
        self.send(command("take", case_id=str(self.primary.pk)), client=worker)
        self.now.return_value += timedelta(days=2)
        Membership.objects.filter(pk=owner.pk).update(enabled=False)
        group = self.group()
        self.assertTrue(group["owner_unavailable"])
        self.send(command("recover_owner", expected_owner=group["owner"], expected_epoch=group["owner_epoch"]),
                  client=self.admin)
        group = self.group()
        self.assertEqual(group["owner"], str(self.actor.pk))
        self.assertFalse(group["owner_unavailable"])
        self.assertEqual(group["input"]["id"], str(self.item.pk))
        self.assertFalse(process_one("lab", self.channel.pk))
        self.model.assert_not_called()

    def test_only_tenant_admin_without_chat_token(self):
        body = self.decision()
        worker, _ = self.employee("operator")
        path = self.target + "/handoff"
        for client in (worker, self.guest):
            self.assertEqual(client.get(self.review_url).status_code, 403)
            self.assertEqual(post(client, path, body).status_code, 403)
        self.assertEqual(self.admin.get(self.review_url, HTTP_X_CHAT_TOKEN="mixed").status_code, 403)
        self.assertEqual(self.admin.post(path, body, content_type="application/json",
                                         HTTP_X_CHAT_TOKEN="mixed").status_code, 403)
        other = Organization.objects.create(name="Other", slug="other")
        Membership.objects.create(tenant=other, user=self.actor.user, role="admin")
        self.assertEqual(self.admin.get(self.review_url.replace("/lab/", "/other/")).status_code, 404)
        self.assertEqual(post(self.admin, path.replace("/lab/", "/other/"), body).status_code, 404)
        self.assertEqual(self.group()["mode"], "auto")

    def test_wrong_case_reserved_event_and_invalid_snapshots(self):
        body = self.decision()
        other = Case.objects.exclude(conversation=self.chat).get()
        self.handoff(dict(body, case_id=str(other.pk)), 404)
        self.assertEqual(self.handoff(dict(body, event_id=str(self.item.pk)), 409)["error"], "event_collision")
        self.assertEqual(self.handoff(dict(body, expected_seq=0), 409)["error"], "stale_history")
        for edit in (dict(expected_seq=True), dict(reason=" "), dict(expected_queue=42),
                     dict(expected_queue=""), dict(case_id="bad")):
            with self.subTest(edit=edit):
                self.handoff(body | edit, 400)
        for query in ("offset=-1", "offset=1&offset=2", "pending_offset=1", "input_id=bad"):
            self.assertEqual(self.admin.get(self.review_url + "?" + query).status_code, 400)
        self.assertEqual(self.group()["mode"], "auto")
