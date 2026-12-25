"""§§3.1.1–2, 3.2.3–6. Lost acknowledgements across the sales queue boundary."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from . import test_confirmations33 as confirmations
from .lab.fulfilment import Result
from .models import Audit, Case, CaseEvent, Operation, Outbox
from .test_api import BASE, Lab, command
from .test_sales60 import QUEUE


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DelayedResultSales(Lab, TransactionTestCase):
    prepare = confirmations.ConfirmationTests.prepare
    start = confirmations.ConfirmationTests.start
    command = confirmations.ConfirmationTests.command
    external = confirmations.ConfirmationTests.external

    def assert_sales(self, available):
        rows = self.staff.get(QUEUE).json()["cases"]
        self.assertEqual([row["id"] for row in rows], [self.case_id] if available else [])
        if rows:
            self.assertEqual(set(rows[0]), {"id", "chat_id", "stage", "updated_at"})
        self.assertEqual(self.staff.get(self.path).status_code, 404)
        if not available:
            self.send(self.pickup, 404, self.staff)

    def exercise(self, profile, outcome):
        self.start(profile)
        self.staff, manager = self.employee("sales")
        self.pickup = command("take_request", case_id=self.case_id)
        self.assert_sales(True)

        # The source received the write. Lose the local result *after* the
        # adapter timeout so only the independently committed claim survives.
        create = Audit.objects.create

        def interrupt(**kwargs):
            if kwargs["topic"] == "simulation.returned":
                raise RuntimeError("interrupted result")
            return create(**kwargs)

        with patch.object(Audit.objects, "create", side_effect=interrupt), \
                self.assertRaisesRegex(RuntimeError, "interrupted result"):
            self.external()
        ticket, = self.source.writes
        self.assertEqual(ticket.offer, self.offer["id"])
        self.assertEqual(self.external(), "pending")
        self.assertTrue(self.send(self.submit)["duplicate"])
        self.assert_sales(False)

        self.now.return_value += timedelta(hours=1)
        review, = self.admin.get(BASE + "/confirmations").json()["operations"]
        self.assertEqual((review["case_id"], review["review_required"]), (self.case_id, True))
        self.source.reply = Result(ticket, "not_found", "missing")
        self.assertEqual(self.external(), "pending")
        self.assert_sales(False)
        self.source.reply = Result(ticket, outcome, "delayed-73")
        self.assertEqual(self.external(), outcome)
        self.assertEqual(self.admin.get(BASE + "/confirmations").json()["operations"], [])
        self.assert_sales(outcome == "failed")

        if outcome == "failed":
            # Roll back the very last part of the pickup. No history can
            # become visible to staff until the entire transaction commits.
            with patch.object(Outbox.objects, "create", side_effect=RuntimeError("lost pickup")), \
                    self.assertRaisesRegex(RuntimeError, "lost pickup"):
                self.send(self.pickup, client=self.staff)
            self.assert_sales(True)
            self.assertFalse(CaseEvent.objects.filter(kind="take").exists())
            self.assertEqual(self.send(self.pickup, client=self.staff)["mode"], "human")
            self.assertTrue(self.send(self.pickup, client=self.staff)["duplicate"])
            self.assertEqual(self.staff.get(QUEUE).json()["cases"], [])
            self.assertEqual(self.staff.get(self.path).json()["contacts"], self.submit["fields"])

        self.assertTrue(self.send(self.submit)["duplicate"])
        self.assertEqual(self.external(), outcome)
        self.assertEqual(self.source.writes, [ticket])
        self.assertEqual(self.source.lookups, [ticket] * 3)
        self.assertEqual(Case.objects.get(pk=self.case_id).assignee, manager if outcome == "failed" else None)
        self.assertEqual(CaseEvent.objects.filter(kind="take").count(), int(outcome == "failed"))
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)
        self.assertCountEqual(Operation.objects.values_list("kind", "state"),
                              [("request", "succeeded"), ("reserve", outcome)])

    def test_hotel_late_denial_allows_exactly_one_pickup(self):
        self.exercise("hotel", "failed")

    def test_sport_late_denial_allows_exactly_one_pickup(self):
        self.exercise("sport", "failed")

    def test_hotel_late_success_keeps_request_out_of_sales(self):
        self.exercise("hotel", "succeeded")

    def test_sport_late_success_keeps_request_out_of_sales(self):
        self.exercise("sport", "succeeded")
