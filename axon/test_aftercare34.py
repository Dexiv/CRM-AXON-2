"""Independent boundaries for the append-only change log and manual decisions."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from . import opening, test_changes34 as changes
from .models import Aftercare, Audit, Case, Customer, Operation
from .test_api import BASE, Lab, accept, command, post


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ReviewTests(Lab, TestCase):
    submit = changes.ChangeTests.submit
    evidence = changes.ChangeTests.evidence
    read = changes.ChangeTests.read
    change = changes.ChangeTests.change
    queue = BASE + "/aftercare"

    def setUp(self):
        super().setUp()
        self.submit(changes.STAY)
        self.url = f"{BASE}/cases/{self.original}/aftercare"
        self.open_event = self.change(check_out="2027-03-08")
        self.draft = self.send(self.open_event)["replacement"]
        self.child = self.draft["case_id"]
        self.submit_change = command("accept", case_id=self.child, offer_id=self.draft["offer"]["id"],
                                     reuse_contact=True)

    def decide(self, revision=2, action="approve"):
        return command(action, expected_revision=revision, offer_id=self.old["id"], reason="Private decision")

    def test_review_retires_only_original_and_reuses_case_contact_on_request(self):
        chat = Case.objects.get(pk=self.original).conversation
        self.assertTrue(opening.single_lineage(chat))
        other = self.send(command("new_case"))["case_id"]
        self.assertFalse(opening.single_lineage(chat))
        fresh = self.send(command("quote", fields=changes.STAY, case_id=other))["offer"]
        self.send(accept(fresh) | dict(case_id=other, fields={"contact":"different@example.invalid"}))
        self.send(self.submit_change | {"fields":{"contact":"other@example.invalid"}}, 400)
        self.send(self.submit_change | {"reuse_contact":1}, 400)
        self.assertNotIn("contact", self.read(self.child)["fields"])
        self.assertEqual(post(self.admin, self.url, self.decide(1)).status_code, 409)
        self.send(self.submit_change)
        self.assertTrue(self.send(self.submit_change)["duplicate"])
        self.assertEqual(self.read(self.child)["fields"]["contact"], "lab@example.invalid")
        self.assertEqual(Customer.objects.get().contacts, {"contact":"different@example.invalid"})
        pending, = self.admin.get(self.queue).json()["requests"]
        self.assertEqual(pending["state"], "pending")
        self.assertEqual(pending["revision"], 2)
        decision = self.decide()
        self.assertEqual(post(self.admin,self.url,decision).json()["aftercare"]["state"], "approved")
        self.assertTrue(post(self.admin,self.url,decision).json()["duplicate"])
        self.assertEqual(self.admin.get(self.queue).json()["requests"], [])
        self.assertNotIn("Private decision", str(self.read(self.original)))
        self.assertEqual(self.evidence(), self.before)
        self.assertEqual(self.read(self.child)["change_of"]["state"], "approved")
        self.send(command("request_cancel", case_id=self.original, offer_id=self.old["id"],
                          expected_revision=3), 409)
        self.send(command("request_cancel", case_id=self.child, offer_id=self.draft["offer"]["id"],
                          expected_revision=0))
        self.assertEqual(self.read(self.child)["aftercare"]["state"], "pending")
        self.assertEqual(self.read(self.original)["aftercare"]["state"], "approved")

    def test_draft_visible_for_rejection_and_old_retry_never_targets_new_branch(self):
        employee, _ = self.employee("other")
        for client in (employee, self.guest):
            self.assertEqual(client.get(self.queue).status_code,403)
            self.assertEqual(client.get(self.url).status_code,403)
        self.assertEqual(self.admin.get(self.queue, {"after":"?"}).status_code,400)
        item, = self.admin.get(self.queue).json()["requests"]
        self.assertEqual(item["state"], "draft")
        self.assertEqual(post(self.admin,self.url,self.decide(1,"reject")).status_code,200)
        self.assertIsNone(self.read(self.child)["offer"])
        self.send(self.submit_change,409)
        self.send(command("quote", case_id=self.child),409)
        new = self.send(self.change(check_out="2027-03-09") | {"expected_revision":2})
        self.assertNotEqual(new["replacement"]["case_id"],self.child)
        original_retry = self.send(self.open_event)
        self.assertEqual(original_retry["replacement_case_id"],self.child)
        self.assertTrue(original_retry["duplicate"])
        self.assertEqual(Aftercare.objects.count(),3)
        self.assertEqual(Operation.objects.count(),1)

    def test_expired_quote_cannot_be_approved_and_withdrawal_retires_child(self):
        self.send(self.submit_change)
        self.now.return_value += timedelta(minutes=6)
        response = post(self.admin, self.url, self.decide())
        self.assertEqual(response.status_code,409)
        self.assertEqual(response.json()["error"], "recheck_required")
        self.send(command("withdraw_request", case_id=self.original, offer_id=self.old["id"],
                          expected_revision=2))
        self.send(command("request_cancel", case_id=self.child, offer_id=self.draft["offer"]["id"],
                          expected_revision=0),409)
        self.assertEqual(self.read(self.child)["change_of"]["state"], "withdrawn")
        self.assertEqual(self.evidence(), self.before)

    def test_database_rejects_missing_child_consent_history_rewrite_and_employee_decision(self):
        original = Aftercare.objects.get()
        _, actor = self.employee("operator")
        record = dict(case=original.case, replacement=original.replacement, tenant=self.org,
                      evidence=original.evidence, offer=original.offer, revision=2, event_id=uuid4())
        with self.assertRaises(IntegrityError), transaction.atomic():
            Aftercare.objects.create(**record,state="pending")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Aftercare.objects.create(**record,state="rejected", actor=actor, reason="review")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Aftercare.objects.filter(pk=original.pk).update(reason="changed")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Aftercare.objects.filter(pk=original.pk).delete()
        self.assertEqual(Aftercare.objects.count(),1)

    def test_rollback_of_review_log_also_rolls_back_child_submission(self):
        create = Audit.objects.create
        def fault(**kwargs):
            if kwargs["topic"] == "aftercare.changed":
                raise RuntimeError("storage unavailable")
            return create(**kwargs)
        with patch.object(Audit.objects,"create",side_effect=fault), self.assertRaises(RuntimeError):
            self.send(self.submit_change)
        self.assertFalse(Operation.objects.filter(case_id=self.child).exists())
        self.assertEqual(Case.objects.get(pk=self.child).stage,"offered")
        self.assertEqual(Aftercare.objects.get().state,"draft")
        self.send(self.submit_change)
        self.assertEqual(Aftercare.objects.count(),2)
