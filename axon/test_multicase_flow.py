"""Conversation-level ownership and case-level memory, with synthetic provider outputs."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase, TransactionTestCase, override_settings

from .models import Audit, Case, CaseEvent, Conversation, Message, Operation, Submission
from .recovery import expire_one
from .test_api import BASE, Lab, NOW, RETREAT, STAY, accept, command, post
from .test_prompt_rehearsal import answer
from .workflow import Pending


class Routing(Lab):
    def read(self, case, client=None):
        response = (client or self.guest).get(self.path, {"case_id": case})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def split(self):
        self.a = self.guest.get(self.path).json()["case_id"]
        self.b = self.send(command("new_case"))["case_id"]

    def general(self):
        url = BASE + "/profiles/desk"
        for data in [dict(action="create", template="general", revision=0), dict(action="publish", revision=1)]:
            result = post(self.admin, url, data)
            self.assertEqual(result.status_code, 200, result.content)
        self.open("desk")
        self.split()

    def offer_questions(self):
        self.split()
        for case, stay, field in ((self.a, STAY, "rooms"), (self.b, RETREAT, "adults")):
            result = self.send(command("quote", fields={k: v for k, v in stay.items() if k != field}, case_id=case))
            self.assertEqual(result["missing"], [field])
        return [self.read(k)["messages"][-1]["seq"] for k in (self.a, self.b)]


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ParallelRequests(Routing, TestCase):
    def test_selection_is_explicit_and_does_not_write_or_invoke_a_model(self):
        self.split()
        self.send(command("quote", case_id=self.a, fields=STAY))
        overview = self.guest.get(self.path).json()
        self.assertTrue(overview["selection_required"])
        self.assertEqual([c["case_id"] for c in overview["cases"]], [self.a, self.b])
        self.assertNotIn("fields", overview)
        self.assertNotIn("offer", overview)
        original = self.read(self.a)
        with patch.object(Pending, "resolve") as model:
            result = self.send(command("message", text="Перенесём на пятницу"), 409)
            self.assertEqual(result["cases"], overview["cases"])
            self.assertTrue(result["question"].endswith("?"))
            model.assert_not_called()
        self.assertEqual(self.read(self.a), original)
        self.assertEqual(self.read(self.b)["messages"], [])
        self.send(command("message", case_id=None, text="Проверка"), 400)
        self.assertEqual(post(self.guest, self.path + "?case_id=" + self.a, command("new_case")).status_code, 400)
        self.assertEqual(post(self.guest, self.path + "?case_id=" + self.a,
                              command("quote", case_id=self.b)).status_code, 400)
        self.assertEqual(self.guest.get(self.path, {"case_id": [self.a, self.b]}).status_code, 400)

    def test_two_numbers_in_reverse_order_go_to_their_own_questions_only(self):
        qa, qb = self.offer_questions()
        first = command("message", text="2", reply_to_seq=qb)
        self.send({**first, "case_id": self.a}, 409)
        self.send({**first, "reply_to_seq": True}, 400)
        self.send({**first, "reply_to_seq": 999}, 404)
        with patch.dict("os.environ", {"AXON_MODEL_ORGS": str(self.org.pk)}), patch(
                "axon.core.model_transport._invoke",
                side_effect=[answer(("adults", 2, "2")), answer(("rooms", 1, "1"))]) as model:
            second = self.send(first)
            self.assertEqual(second["case_id"], self.b)
            self.assertTrue(self.send(first)["duplicate"])
            collision = self.send({**first, "reply_to_seq": qa}, 409)
            self.assertEqual(collision["error"], "event_collision")
            self.assertNotIn("rooms", self.read(self.a)["fields"])
            self.send(command("message", text="1", reply_to_seq=qa))
            self.assertEqual(model.call_count, 2)
            for call, field, sample in zip(model.call_args_list, ("adults", "rooms"), (RETREAT, STAY)):
                packet = call.args[0]
                self.assertEqual(packet["asked"], [field])
                self.assertEqual(packet["facts"]["check_in"], sample["check_in"])
                self.assertNotIn("case_id", packet)
            self.assertEqual(self.send(command("message", text="1", reply_to_seq=qa), 409)["error"],
                             "stale_question")
        self.assertEqual(self.read(self.a)["fields"], STAY)
        self.assertEqual(self.read(self.b)["fields"], RETREAT)
        self.assertNotIn(RETREAT["check_in"], str(self.read(self.a)["messages"]))
        self.assertNotIn(STAY["check_in"], str(self.read(self.b)["messages"]))
        trace = Audit.objects.get(topic="case.command", payload__event=first["event_id"]).payload
        self.assertEqual(trace["reply_to_seq"], qb)
        self.assertFalse(Operation.objects.exists())

    def test_expired_question_cannot_bind_a_short_reply(self):
        qa, _ = self.offer_questions()
        self.now.return_value = NOW + timedelta(minutes=15)
        result = self.send(command("message", text="1", reply_to_seq=qa), 409)
        self.assertEqual(result["error"], "stale_question")
        self.assertNotIn("rooms", self.read(self.a)["fields"])

    def test_separate_public_and_private_answers_and_submissions(self):
        self.general()
        ready = self.send(command("update", case_id=self.a, fields={"subject": "А", "callback": False}, revision=0))
        other = self.send(command("update", case_id=self.b, fields={"subject": "Б", "callback": True}, revision=0))
        self.assertEqual(other["missing"], ["phone"])
        self.send(command("submit", case_id=self.b, revision=ready["revision"]), 409)
        self.send(command("submit", case_id=self.a, revision=ready["revision"]))
        self.assertEqual(self.read(self.b)["missing"], ["phone"])
        self.send(command("update", case_id=self.b, fields={"phone": "synthetic"}, revision=1))
        self.send(command("submit", case_id=self.b, revision=2))
        self.assertNotIn("synthetic", str(self.read(self.a)))
        self.assertEqual(Submission.objects.count(), 2)
        self.assertNotEqual(self.read(self.a)["submission"], self.read(self.b)["submission"])

    def test_contact_on_a_submitted_case_stays_attached_to_that_request(self):
        self.split()
        for case, value in [(self.a, "first@example.invalid"), (self.b, "next@example.invalid")]:
            offer = self.send(command("quote", case_id=case, fields=STAY))["offer"]
            self.send({**accept(offer), "case_id": case, "fields": {"contact": value}})
        for case, value in [(self.a, "first@example.invalid"), (self.b, "next@example.invalid")]:
            detail = self.read(case, self.admin)
            self.assertEqual(detail["contacts"], {"contact": value})
            self.assertEqual(detail["contact_source"], "case")
            rows = self.admin.get(BASE + "/cases", {"q": value}).json()["cases"]
            self.assertEqual([r["id"] for r in rows], [case])

    def test_takeover_is_atomic_for_both_cases_and_cancels_live_offers(self):
        self.split()
        old = self.send(command("quote", case_id=self.a, fields=STAY))["offer"]
        staff, owner = self.employee("operator")
        self.send(command("handoff", case_id=self.b))
        for case in (self.a, self.b):
            self.assertEqual(self.read(case)["mode"], "waiting")
            self.assertIsNone(self.read(case)["offer"])
        self.send({**accept(old), "case_id": self.a}, 409)
        self.assertFalse(Operation.objects.exists())
        self.send(command("take", case_id=self.a), client=staff)
        self.send(command("reply", case_id=self.b, text="Ответ по второй заявке"), client=staff)
        self.assertNotIn("Ответ по второй", str(self.read(self.a)["messages"]))
        snapshot = self.read(self.b, self.admin)
        owner.enabled = False
        owner.save(update_fields=["enabled"])
        event = command("recover_owner", expected_owner=snapshot["owner"], expected_epoch=snapshot["owner_epoch"])
        self.send(event, client=self.admin)
        self.assertTrue(self.send(event, client=self.admin)["duplicate"])
        for case in (self.a, self.b):
            detail = self.read(case, self.admin)
            self.assertEqual((detail["mode"], detail["owner"]), ("human", str(self.actor.pk)))
            self.assertEqual(Case.objects.get(pk=case).assignee, self.actor)
            actions = {row["payload"]["action"] for row in detail["changes"]}
            self.assertTrue({"take", "handoff", "recover_owner"} <= actions)
        self.assertEqual(self.read(self.a)["fields"], STAY)
        self.assertEqual(self.read(self.b)["fields"], {})
        self.send(command("new_case"), 409)

    def test_inconsistent_assignment_cannot_be_overwritten_or_disclosed(self):
        self.split()
        staff, _ = self.employee("operator")
        self.send(command("handoff", case_id=self.a))
        Case.objects.filter(pk=self.b).update(assignee=self.actor)
        result = self.send(command("take", case_id=self.a), 409, staff)
        self.assertEqual(result["error"], "projection_mismatch")
        self.assertEqual(Case.objects.get(pk=self.b).assignee, self.actor)
        Case.objects.filter(pk=self.b).update(assignee=None)
        self.send(command("take", case_id=self.a), client=staff)
        Case.objects.filter(pk=self.b).update(assignee=self.actor)
        self.assertNotIn(self.b, str(self.read(self.a, staff)))
        self.assertEqual(staff.get(self.path, {"case_id": self.b}).status_code, 404)


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class InterruptedRequests(Routing, TransactionTestCase):
    def test_pending_turn_cannot_be_consumed_by_a_different_case(self):
        self.general()
        event = command("message", case_id=self.b, text="Тема")
        with patch.object(Pending, "resolve", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.send(event)
        self.assertEqual(self.send({**event, "case_id": self.a}, 409)["error"], "event_collision")
        for update in [command("update", case_id=self.a, fields={"subject": "Иное"}, revision=0),
                       command("new_case")]:
            self.assertEqual(self.send(update, 409)["error"], "interpretation_pending")
        self.send(command("update", case_id=self.b, fields={"subject": "Поправка"}, revision=0))
        self.send(event, 409)
        self.assertEqual(self.read(self.b)["fields"], {"subject": "Поправка"})
        self.assertEqual(self.read(self.a)["fields"], {})

    def test_late_reply_cannot_mutate_a_sibling_after_takeover(self):
        self.split()
        responses = []
        def interrupt(pending):
            self.send(command("handoff", case_id=self.a))
            self.send(command("take", case_id=self.a), client=self.admin)
            responses.append(pending.turn_id)
            return pending.turn_id, None, "fixture"
        with patch.object(Pending, "resolve", interrupt):
            result = self.send(command("message", case_id=self.b, text="Пример"))
        self.assertEqual(len(responses), 1)
        self.assertEqual(result["mode"], "human")
        self.assertEqual(self.read(self.a)["fields"], {})
        self.assertEqual(self.read(self.b)["fields"], {})
        self.assertFalse(Message.objects.filter(author="assistant").exists())

    def test_recovery_uses_original_case_and_preserves_interrupted_signature(self):
        _, qb = self.offer_questions()
        event = command("message", reply_to_seq=qb, text="2")
        with patch.object(Pending, "resolve", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.send(event)
        self.now.return_value += timedelta(seconds=65)
        self.assertTrue(expire_one(self.org.slug))
        self.assertFalse(expire_one(self.org.slug))
        self.assertEqual(self.read(self.b, self.admin)["reason"], "interpretation_timeout")
        self.assertEqual(self.read(self.a, self.admin)["reason"], "conversation_handoff")
        changed = dict(event_id=event["event_id"], action="message", text="2", case_id=self.b)
        self.assertEqual(self.send(changed, 409)["error"], "event_collision")
        self.assertEqual(self.send(event)["mode"], "waiting")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 2)

    def test_missing_old_history_does_not_starve_valid_reservations(self):
        orphan = Conversation.objects.get()
        orphan.pending_input = uuid4()
        orphan.pending_since = NOW - timedelta(days=1)
        orphan.save()
        self.open("sport")
        with patch.object(Pending, "resolve", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.send(command("message", text="Пример"))
        self.now.return_value += timedelta(minutes=2)
        self.assertTrue(expire_one(self.org.slug))
        self.assertEqual(self.guest.get(self.path).json()["mode"], "waiting")
        self.assertFalse(expire_one(self.org.slug))
        orphan.refresh_from_db()
        self.assertIsNotNone(orphan.pending_input)

