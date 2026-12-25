"""§§3.1.1–2, 3.2.3–6. Hotel sales and reconciliation on one synthetic request."""
import os
from datetime import timedelta
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from . import test_confirmations33 as confirmations
from .core import openai_provider
from .core.common import Conflict
from .lab.fulfilment import Result, simulate
from .models import CaseEvent, DealTransition, Operation
from .test_api import BASE, Lab, command, post
from .test_deal_commands import deal_url, move
from .test_guard35 import read


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class HotelSupplierJourney(Lab, TransactionTestCase):
    prepare = confirmations.ConfirmationTests.prepare
    start = confirmations.ConfirmationTests.start
    command = confirmations.ConfirmationTests.command
    external = confirmations.ConfirmationTests.external

    def setUp(self):
        super().setUp()
        self.start()
        self.assertEqual((self.offer["rate_id"], self.offer["total"]), ("ny-package", "20000.00"))
        self.staff, self.owner = self.employee("sales")
        self.take = command("take_request", case_id=self.case_id)
        self.deal = deal_url(self.case_id)

    def queue(self):
        return [row["id"] for row in self.staff.get(BASE + "/cases?queue=sales").json()["cases"]]

    def transition(self, target, **extra):
        state = self.staff.get(self.deal).json()
        return move(target, expected_revision=state["revision"],
                    expected_case_revision=state["case_revision"], **extra)

    def test_sales_owner_cannot_close_from_old_tab_until_late_success(self):
        self.assertEqual(self.queue(), [self.case_id])
        self.send(self.take, client=self.staff)
        review = post(self.staff, self.deal, self.transition("reviewing"))
        self.assertEqual(review.status_code, 200, review.content)
        close = self.transition("processed")
        self.cmd = self.command()
        self.assertEqual(self.external(), "unknown")
        ticket, = self.source.writes
        self.assertEqual(ticket.offer, self.offer["id"])
        self.assertEqual(self.staff.get(self.url).status_code, 403)
        self.assertNotIn("operations", self.guest.get(self.path).json())
        self.source.reply = Result(ticket, "not_found", "absent")
        self.assertEqual(self.external(), "unknown")
        with self.assertRaisesRegex(Conflict, "operation_exists"):
            simulate("lab", self.case_id, self.actor.pk, self.command(), self.source)
        for body in (close, self.transition("declined", reason="Нет ответа")):
            blocked = post(self.staff, self.deal, body)
            self.assertEqual(blocked.status_code, 409, blocked.content)
            self.assertEqual(blocked.json()["error"], "operation_unresolved")

        self.now.return_value += timedelta(hours=1)
        self.source.reply = Result(ticket, "succeeded", "hotel-62")
        self.assertEqual(self.external(), "succeeded")
        self.assertEqual(post(self.staff, self.deal, close).json()["kind"], "completed")
        self.assertTrue(post(self.staff, self.deal, close).json()["duplicate"])
        self.assertEqual(self.external(), "succeeded")
        self.assertEqual((self.source.writes, self.source.lookups), ([ticket], [ticket, ticket]))
        self.assertEqual(Operation.objects.get(pk=ticket.operation).receipt, "fixture:hotel-62")
        decision = DealTransition.objects.get(target="processed", actor=self.owner)
        self.assertEqual(decision.evidence["record"], str(Operation.objects.get(kind="request").pk))
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)

    def test_only_definite_failure_returns_unassigned_request_to_sales(self):
        self.assertEqual(self.queue(), [self.case_id])
        self.assertEqual(self.external(), "unknown")
        ticket, = self.source.writes
        self.assertEqual(self.queue(), [])
        self.send(self.take, 404, self.staff)
        # Even if the reader picks the old price, the guest needs the unresolved status.
        with patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk), AXON_AFTERCARE_ORGS=str(self.org.pk),
                        AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"), \
                patch.object(openai_provider, "_post", return_value=read("consult", "total:1")):
            answer = self.send(command("message", text="Какая итоговая сумма?"))
        self.assertIn("сверить", answer["reply"])
        self.assertNotIn("KGS", answer["reply"])
        self.assertIsNone(answer["proposal"])
        self.assertEqual(self.external(), "unknown")
        self.assertEqual(self.queue(), [])
        self.source.reply = Result(ticket, "failed", "denied-62")
        self.assertEqual(self.external(), "failed")
        self.assertEqual(self.queue(), [self.case_id])
        self.send(self.take, client=self.staff)
        self.assertTrue(self.send(self.take, client=self.staff)["duplicate"])
        self.assertEqual(self.external(), "failed")
        self.assertEqual((self.source.writes, self.source.lookups), ([ticket], [ticket, ticket]))
        operations = self.staff.get(self.path).json()["operations"]
        self.assertCountEqual([(row["kind"], row["state"]) for row in operations],
                              [("request", "succeeded"), ("reserve", "failed")])
