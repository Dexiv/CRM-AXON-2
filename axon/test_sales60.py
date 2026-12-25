"""Prove access and single ownership through the same API an employee uses."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings

from .models import Case, CaseEvent, Conversation, Message, Operation
from .test_api import BASE, Lab, command, accept, post
from .test_intake import General
from .test_deal_commands import DealLab, move

QUEUE = BASE + "/cases?queue=sales"


def take(case):
    return command("take_request", case_id=str(case.pk))


@override_settings(AXON_FIXTURES=True)
class Sales(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.staff, self.owner = self.employee("sales")
        self.case = Case.objects.get()
        self.offer = self.issue()

    def rows(self):
        return self.staff.get(QUEUE).json()["cases"]

    def test_only_a_submitted_request_opens_access_and_only_after_take(self):
        self.assertEqual(self.rows(), [])
        self.send(take(self.case), 404, self.staff)
        self.send(accept(self.offer))
        row, = self.rows()
        self.assertEqual(set(row), {"id", "stage", "updated_at", "chat_id"})
        self.assertEqual(row["id"], str(self.case.pk))
        self.assertEqual(self.staff.get(self.path).status_code, 404)
        self.assertEqual(self.staff.get(QUEUE+"&q=lab").status_code, 400)
        self.assertEqual(self.guest.get(QUEUE).status_code, 403)
        self.send(take(self.case), 403)
        self.send(command("take_request"), 400, self.staff)
        event = take(self.case)
        self.assertEqual(self.send(event, client=self.staff)["mode"], "human")
        self.assertTrue(self.send(event, client=self.staff)["duplicate"])
        self.assertEqual(self.rows(), [])
        data = self.staff.get(self.path).json()
        self.assertEqual(data["contacts"]["contact"], "lab@example.invalid")
        self.assertEqual(data["reason"], "sales_request")
        self.assertEqual(data["offer_history"][0]["id"], self.offer["id"])
        before = Message.objects.filter(author="assistant").count()
        self.send(command("message", text="Лучше после обеда"))
        reply = command("reply", text="Хорошо, свяжусь после обеда.")
        self.send(reply, client=self.staff)
        self.send(reply, client=self.staff)
        self.assertEqual(Message.objects.filter(author="employee").count(), 1)
        self.assertEqual(Message.objects.filter(author="assistant").count(), before)
        self.assertEqual(self.guest.get(self.path).json()["messages"][-1]["body"], reply["text"])
        self.assertEqual(Operation.objects.get().kind, "request")
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)

    def test_missing_proof_cannot_unlock_history(self):
        self.send(accept(self.offer))
        with patch("axon.deals.submission_evidence", return_value=None):
            self.send(take(self.case), 409, self.staff)
        self.assertEqual(self.staff.get(self.path).status_code, 404)
        self.assertFalse(CaseEvent.objects.filter(kind="take").exists())

    def test_stage_alone_never_enters_sales(self):
        Case.objects.update(stage="requested")
        self.assertEqual(self.rows(), [])
        self.send(take(self.case), 404, self.staff)

    def test_active_interpretation_is_not_discarded(self):
        self.send(accept(self.offer))
        Conversation.objects.update(pending_input=uuid4(), pending_since=self.now.return_value)
        self.send(take(self.case), 409, self.staff)
        self.assertIsNotNone(Conversation.objects.get().pending_input)
        self.assertFalse(CaseEvent.objects.filter(kind="take").exists())

    def test_scope_is_one_conversation_and_all_its_cases(self):
        self.send(accept(self.offer))
        self.send(command("new_case"))
        other = Case.objects.exclude(pk=self.case.pk).get()
        self.send(take(other), 404, self.staff)
        self.send(take(self.case), client=self.staff)
        self.assertEqual(Case.objects.filter(assignee=self.owner).count(), 2)
        for case in (other, self.case):
            data = self.staff.get(self.path, {"case_id": str(case.pk)}).json()
            self.assertEqual(data["mode"], "human")
        self.open()
        self.assertEqual(self.staff.get(self.path).status_code, 404)

    def test_interrupted_followup_visible_to_new_owner(self):
        from .followup import scope
        from .models import RequestReading
        self.send(accept(self.offer))
        chat = Conversation.objects.get()
        text = "Лучше пишите здесь"
        RequestReading.objects.create(tenant=self.org, conversation=chat, event_id=uuid4(),
                                      scope=scope(chat), body=text)
        self.send(take(self.case), client=self.staff)
        last = self.staff.get(self.path).json()["followup"][-1]
        self.assertEqual((last["text"], last["status"]), (text, "unprocessed"))

    def test_waiting_still_requires_normal_take(self):
        self.send(accept(self.offer))
        self.send(command("handoff"))
        self.assertEqual(self.rows(), [])
        self.send(take(self.case), 404, self.staff)
        self.send(command("take"), client=self.staff)


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Disposition(DealLab, TestCase):
    def test_lost_deal_removed_even_if_old_receipt_remains(self):
        staff, _ = self.employee("sales")
        self.send(accept(self.issue()))
        self.case.refresh_from_db()
        self.assertEqual(len(staff.get(QUEUE).json()["cases"]), 1)
        self.change(move("lost", reason="Customer declined", expected_case_revision=self.case.revision))
        self.assertEqual(staff.get(QUEUE).json()["cases"], [])
        self.send(take(self.case), 404, staff)

    def test_new_submission_after_lost_needs_review(self):
        staff, _ = self.employee("sales")
        self.change(move("lost", reason="Declined"))
        self.send(accept(self.issue()))
        self.send(take(self.case), client=staff)


class ConfiguredSales(General, TestCase):
    def test_generic_submission_uses_the_same_queue(self):
        staff, _ = self.employee("sales")
        step = self.send(command("update", revision=0, fields={"subject":"Test", "callback":False}))
        self.send(command("submit", revision=step["revision"]))
        case = Case.objects.get(conversation_id=self.path.split("/")[-1])
        self.assertEqual(staff.get(QUEUE).json()["cases"][0]["id"], str(case.pk))
        self.send(take(case), client=staff)
        self.assertEqual(staff.get(self.path).json()["mode"], "human")
        self.assertFalse(Operation.objects.exists())


@override_settings(AXON_FIXTURES=True)
class CompetingSales(Lab, TransactionTestCase):
    def test_only_one_can_take_received_request(self):
        self.send(accept(self.issue()))
        case = Case.objects.get()
        clients = [self.employee(name) for name in ("ann", "ben")]
        barrier = Barrier(2)

        def race(pair):
            client, actor = pair
            try:
                barrier.wait(timeout=10)
                status = post(client, self.path, take(case)).status_code
                return status, client.get(self.path).status_code, actor.pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = sorted(pool.map(race, clients))
        self.assertEqual((first[:2], second[:2]), ((200, 200), (404, 404)))
        self.assertEqual(Conversation.objects.get().owner_id, first[2])
        self.assertEqual(CaseEvent.objects.filter(kind="take").count(), 1)
