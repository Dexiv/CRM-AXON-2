"""3.1.1–2, 3.2.3–6. Reconcile a single submitted case without another provider write."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import connection, connections, transaction
from django.test import Client, TransactionTestCase, override_settings

from .core.common import Conflict
from .lab.fulfilment import Result, simulate
from .models import Audit, Case, CaseEvent, DealTransition, Message, Operation, Outbox
from .test_api import BASE, NOW, STAY, Lab, accept, command, post
from . import test_deal_evidence as deal


class Source:
    """Record the write before dropping the response, away from the CRM transaction."""
    def __init__(self):
        self.writes, self.lookups = [], []
        self.reply = None

    def submit(self, ticket):
        assert not connection.in_atomic_block
        self.writes.append(ticket)
        raise TimeoutError("must never be copied to history")

    def status(self, ticket):
        assert not connection.in_atomic_block
        self.lookups.append(ticket)
        return self.reply


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ConfirmationTests(Lab, TransactionTestCase):
    prepare = deal.DealEvidenceTests.prepare
    move = deal.DealEvidenceTests.move

    def start(self, profile="hotel"):
        self.prepare(profile, ["adults"] if profile == "hotel" else ["participants"])
        self.url = f"{BASE}/cases/{self.case_id}/confirmation"
        self.offer = self.issue(STAY if profile=="hotel" else
                                {"service":"yoga","kind":"class","participants":2,"session_id":"slot-1"})
        self.submit = accept(self.offer)
        self.send(self.submit)
        self.source = Source()
        self.cmd = self.command()

    def command(self):
        state = self.admin.get(self.url).json()
        return dict(event_id=str(uuid4()), offer_id=self.offer["id"],
                    expected_case_revision=state["case_revision"], expected_deal_revision=state["deal_revision"])

    def external(self):
        return simulate("lab", self.case_id, self.actor.pk, self.cmd, self.source)

    def review(self, **changes):
        op = Operation.objects.get(case_id=self.case_id, kind="reserve")
        return self.command() | dict(action="resolve", operation_id=str(op.pk), outcome="succeeded",
                                     reference="A-10", reason="Сверено с источником") | changes

    def manual(self, **changes):
        return self.command() | dict(action="confirm", reference="A-10", reason="Сверено") | changes

    def snapshot(self):
        return (Message.objects.count(), CaseEvent.objects.count(), DealTransition.objects.count(),
                Case.objects.get(pk=self.case_id).revision)

    def test_response_lost_then_status_after_expiry_reopens_crm_outcomes(self):
        self.start()
        self.move("reviewing")
        self.cmd = self.command()
        before = self.snapshot()
        self.assertEqual(self.external(),"unknown")
        written, = self.source.writes
        self.move("processed",allowed=False)
        self.move("declined",allowed=False)
        self.now.return_value += timedelta(hours=1)
        self.source.reply = Result(written,"succeeded","hotel-11")
        self.assertEqual(self.external(),"succeeded")
        self.assertEqual(self.external(),"succeeded")
        self.assertEqual(self.source.lookups,[written])
        self.assertEqual(self.source.writes,[written])
        self.assertEqual(self.snapshot(),before)
        self.assertTrue(self.send(self.submit)["duplicate"])
        op = Operation.objects.get(pk=written.operation)
        self.assertEqual(op.receipt,"fixture:hotel-11")
        self.assertEqual(Audit.objects.filter(topic="simulation.reconciled").count(),1)
        self.move("processed")

    def test_sport_ambiguous_answers_then_definite_rejection(self):
        self.start("sport")
        self.external()
        ticket, = self.source.writes
        for result in (None, "ok", Result(ticket,"failed",""), Result(ticket,"not_found","absent"),
                       Result(ticket,"succeeded"," "), Result(ticket,"succeeded","bad\nvalue")):
            self.source.reply = result
            self.assertEqual(self.external(),"unknown")
        for name in ("tenant","case","offer","key","operation","terms"):
            self.source.reply = Result(replace(ticket,**{name:"unrelated"}),"succeeded","wrong")
            self.assertEqual(self.external(),"unknown")
        self.assertEqual(post(self.admin,self.url,self.manual()).status_code,409)
        self.source.reply = Result(ticket,"failed","declined-11")
        self.assertEqual(self.external(),"failed")
        self.assertEqual(self.external(),"failed")
        self.assertEqual(self.source.writes,[ticket])
        self.assertEqual(self.admin.get(self.url).json()["operations"][0]["state"],"failed")
        self.assertNotIn("must never",str(list(Audit.objects.values_list("payload",flat=True))))

    def test_rollback_after_external_success_never_reissues(self):
        self.start()
        def accepted(ticket):
            self.source.writes.append(ticket)
            self.source.reply = Result(ticket,"succeeded","abc")
            return self.source.reply
        self.source.submit = accepted
        create = Audit.objects.create
        def fault(**kwargs):
            if kwargs["topic"] == "simulation.returned":
                raise RuntimeError
            return create(**kwargs)
        with patch.object(Audit.objects,"create",side_effect=fault), self.assertRaises(RuntimeError):
            self.external()
        self.assertEqual(Operation.objects.get(kind="reserve").state,"pending")
        self.assertEqual(self.external(),"succeeded")
        self.assertEqual(self.source.writes,self.source.lookups)
        self.assertEqual(len(self.source.writes),1)

    def test_aged_claim_requires_explicit_review_not_automatic_failure(self):
        self.start()
        with patch.object(self.source,"submit",side_effect=SystemExit), self.assertRaises(SystemExit):
            self.external()
        self.assertEqual(self.external(),"pending")
        mark = self.review(action="mark_unknown")
        del mark["reference"], mark["outcome"]
        def review_due():
            item, = self.admin.get(BASE + "/confirmations").json()["operations"]
            self.assertEqual(item["state"], "pending")
            return item["review_required"]
        self.now.return_value = NOW + timedelta(minutes=15, microseconds=-1)
        self.assertFalse(review_due())
        self.assertEqual(post(self.admin,self.url,mark).status_code,409)
        self.now.return_value = NOW+timedelta(minutes=15)
        self.assertTrue(review_due())
        self.assertEqual(post(self.admin,self.url,mark).json()["operations"][0]["state"],"unknown")
        self.assertTrue(post(self.admin,self.url,mark).json()["duplicate"])
        self.assertEqual(self.external(),"unknown")
        self.assertEqual(self.source.writes,[])
        self.assertEqual(post(self.admin,self.url,self.review(outcome="failed")).status_code,200)
        self.assertEqual(self.external(),"failed")

    def test_replay_authorization_case_and_original_offer(self):
        self.start()
        self.external()
        body = self.review()
        before = self.snapshot()
        employee,_ = self.employee("operator")
        for forbidden in (self.guest, employee):
            self.assertEqual(post(forbidden,self.url,body).status_code,403)
        self.assertEqual(self.admin.get(self.url,HTTP_X_CHAT_TOKEN="bad").status_code,403)
        for delta, status in ((dict(offer_id=str(uuid4())),409), (dict(operation_id=str(uuid4())),409),
                              (dict(expected_case_revision=0),409), (dict(expected_deal_revision=2),409),
                              (dict(reference=" "),400), (dict(reason=""),400), (dict(outcome="unknown"),400),
                              (dict(event_id=self.submit["event_id"]),409)):
            self.assertEqual(post(self.admin,self.url,body | delta).status_code,status)
        self.assertEqual(self.admin.get(self.url.replace(self.case_id,str(uuid4()))).status_code,404)
        self.assertEqual(post(self.admin,self.url,body).status_code,200)
        self.assertTrue(post(self.admin,self.url,body).json()["duplicate"])
        self.assertEqual(post(self.admin,self.url,body | dict(reason="Иное")).status_code,409)
        self.assertEqual(post(self.admin,self.url,self.review()).status_code,409)
        self.assertEqual(before,self.snapshot())
        self.assertEqual(Audit.objects.filter(topic="confirmation.resolve").count(),1)
        self.assertNotIn(body["reason"],str(list(Outbox.objects.values_list("payload",flat=True))))
        self.assertEqual(len(self.source.writes),1)

    def test_no_submission_wrong_offer_and_closed_deal(self):
        self.prepare()
        self.url = f"{BASE}/cases/{self.case_id}/confirmation"
        self.offer = self.issue()
        self.assertEqual(post(self.admin,self.url,self.manual()).status_code,409)
        old = self.offer
        self.offer = self.issue(dict(STAY, check_out="2027-01-04"))
        self.send(accept(self.offer))
        self.assertEqual(post(self.admin,self.url,self.manual(offer_id=old["id"])).status_code,409)
        self.move("reviewing")
        self.move("processed")
        self.assertEqual(post(self.admin,self.url,self.manual()).status_code,409)
        self.assertEqual(Operation.objects.count(),1)

    def test_fixture_has_no_production_route_or_uncommitted_dispatch(self):
        self.start()
        with self.settings(AXON_FIXTURES=False):
            self.assertEqual(post(self.admin, self.url, self.manual()).status_code, 403)
        with self.settings(AXON_FIXTURES=False), self.assertRaises(PermissionDenied):
            self.external()
        with transaction.atomic(), self.assertRaises(RuntimeError):
            self.external()
        self.now.return_value += timedelta(hours=2)
        with self.assertRaises(Conflict):
            self.external()
        self.assertEqual(Operation.objects.count(),1)
        self.assertFalse(self.source.writes)

    def test_manual_confirmation_removes_request_from_sales_queue(self):
        self.start()
        staff, _ = self.employee("sales")
        url = BASE + "/cases?queue=sales"
        self.assertEqual(staff.get(url).json()["cases"][0]["id"], str(self.case_id))
        self.assertEqual(post(self.admin, self.url, self.manual()).status_code, 200)
        self.assertEqual(staff.get(url).json()["cases"], [])
        self.send(command("take_request", case_id=str(self.case_id)), 404, staff)

    def test_review_queue_is_private_and_reused_provider_receipt_needs_investigation(self):
        self.start()
        self.assertEqual(post(self.admin, self.url, self.manual()).status_code, 200)
        self.open()
        self.case_id = self.guest.get(self.path).json()["case_id"]
        self.url = f"{BASE}/cases/{self.case_id}/confirmation"
        self.offer = self.issue()
        self.send(accept(self.offer))
        self.cmd = self.command()

        def reused(ticket):
            self.source.writes.append(ticket)
            return Result(ticket, "succeeded", "A-10")

        self.source.submit = reused
        before = self.snapshot()
        self.assertEqual(self.external(), "unknown")
        self.assertEqual(before, self.snapshot())
        self.assertTrue(Audit.objects.filter(payload__reason="receipt_already_bound").exists())
        queue = BASE + "/confirmations"
        employee, _ = self.employee("reviewer")
        for forbidden in (self.guest, employee):
            self.assertEqual(forbidden.get(queue).status_code, 403)
        self.assertEqual(self.admin.get(queue, HTTP_X_CHAT_TOKEN="bad").status_code, 403)
        self.assertEqual(self.admin.get(queue + "?after=bad").status_code, 400)
        entry, = self.admin.get(queue).json()["operations"]
        self.assertEqual(entry["case_id"], self.case_id)
        self.assertTrue(entry["review_required"])
        self.assertNotIn("receipt", entry)
        self.assertEqual(self.admin.get(queue, {"after": entry["id"]}).json()["operations"], [])
        self.source.reply = Result(self.source.writes[0], "succeeded", "A-11")
        self.assertEqual(self.external(), "succeeded")
        self.assertEqual(self.admin.get(queue).json()["operations"], [])
        self.assertEqual(self.source.writes, self.source.lookups)

    def test_concurrent_retry_only_reads_pending_and_does_not_downgrade_success(self):
        self.start()
        sent, release = Event(), Event()

        def delayed(ticket):
            self.source.writes.append(ticket)
            sent.set()
            release.wait(15)
            raise TimeoutError

        def dispatch():
            try:
                return self.external()
            finally:
                connections.close_all()

        self.source.submit = delayed
        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(dispatch)
            try:
                self.assertTrue(sent.wait(10))
                self.assertEqual(self.external(), "pending")
                self.source.reply = Result(self.source.writes[0], "succeeded", "once")
                self.assertEqual(self.external(), "succeeded")
            finally:
                release.set()
            self.assertEqual(first.result(timeout=10), "succeeded")
        self.assertEqual(len(self.source.writes), 1)
        self.assertEqual(self.source.lookups, self.source.writes * 2)
        self.assertEqual(Operation.objects.get(kind="reserve").receipt, "fixture:once")

    def test_conflicting_resolutions_are_serialized_and_receipt_cannot_be_reused(self):
        self.start()
        self.external()
        commands = [self.review(reference=code) for code in ("win-a","win-b")]
        barrier = Barrier(2)
        def race(data):
            try:
                client = Client()
                client.cookies.update(self.admin.cookies)
                barrier.wait(timeout=10)
                return post(client,self.url,data).status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(race,commands),[200,409])
        winner = Operation.objects.get(kind="reserve").receipt.split(":")[1]
        self.open()
        self.case_id = self.guest.get(self.path).json()["case_id"]
        self.url = f"{BASE}/cases/{self.case_id}/confirmation"
        self.offer = self.issue()
        self.send(accept(self.offer))
        result = post(self.admin,self.url,self.manual(reference=winner))
        self.assertEqual(result.status_code,409)
        self.assertEqual(result.json()["error"],"receipt_already_bound")
        self.assertEqual(post(self.admin,self.url,self.manual(reference="new")).status_code,200)
