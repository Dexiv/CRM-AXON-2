"""3.1.1–2, 3.2.3–6. Cancellation of one submitted CRM request, on both sales profiles."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import Client, TransactionTestCase, override_settings

from . import test_confirmations33 as confirmations
from .core.common import Conflict
from .lab.fulfilment import Result
from .models import Audit, Case, CaseEvent, DealTransition, Message, Offer, Operation, Outbox
from .test_api import BASE, STAY, Lab, accept, command, post
from .test_races33 import ConsentRaces


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class CancellationTests(Lab, TransactionTestCase):
    # Exercise the same profile, CRM, provider and PostgreSQL lock harness as 0.33.
    prepare = confirmations.ConfirmationTests.prepare
    move = confirmations.ConfirmationTests.move
    start = confirmations.ConfirmationTests.start
    command = confirmations.ConfirmationTests.command
    manual = confirmations.ConfirmationTests.manual
    external = confirmations.ConfirmationTests.external
    request = ConsentRaces.request
    race = ConsentRaces.race

    @property
    def review_url(self):
        return f"{BASE}/cases/{self.case_id}/aftercare"

    def cancel(self, revision=0):
        return command("request_cancel", case_id=self.case_id, offer_id=self.offer["id"],
                       expected_revision=revision)

    def withdraw(self, revision=1):
        return command("withdraw_request", case_id=self.case_id, offer_id=self.offer["id"],
                       expected_revision=revision)

    def decision(self, action="approve", revision=1):
        return command(action, offer_id=self.offer["id"], expected_revision=revision,
                       reason="Проверена исходная заявка №34")

    def review(self, body, status=200, client=None):
        result = post(client or self.admin, self.review_url, body)
        self.assertEqual(result.status_code, status, result.content)
        return result.json()

    def check_state(self, state, revision, response=None):
        detail = self.guest.get(self.path, {"case_id": self.case_id}).json()
        for data in (detail, response) if response is not None else (detail,):
            row = data["aftercare"]
            self.assertEqual((row["offer_id"], row["state"], row["revision"]),
                             (self.offer["id"], state, revision))
        self.assertNotIn("Проверена исходная заявка №34", str(detail))

    def confirm(self, status):
        response = post(self.admin, self.url, self.manual())
        self.assertEqual(response.status_code, status, response.content)

    def original(self):
        scope = {"case_id": self.case_id}
        return (Case.objects.values("fields", "stage").get(pk=self.case_id),
                Offer.objects.values().get(pk=self.offer["id"]),
                CaseEvent.objects.values().get(**scope, kind="consent"),
                Operation.objects.values().get(**scope, kind="request"))

    def counts(self):
        return tuple(model.objects.count() for model in
                     (Audit, Outbox, Message, CaseEvent, DealTransition, Operation))

    def test_hotel_approval_preserves_consent_and_only_allows_loss(self):
        self.start()
        before = self.original()
        self.move("reviewing")
        self.check_state("pending", 1, self.send(self.cancel()))
        self.confirm(409)
        with self.assertRaises(Conflict):
            self.external()
        self.move("processed", allowed=False)
        self.move("declined", allowed=False)
        self.check_state("approved", 2, self.review(self.decision()))
        self.confirm(409)
        with self.assertRaises(Conflict):
            self.external()
        self.assertEqual(self.source.writes, [])
        self.assertEqual(Operation.objects.count(), 1)
        self.move("processed", allowed=False)
        self.move("declined")
        self.assertEqual(self.original(), before)
        self.assertTrue(self.send(self.submit)["duplicate"])
        self.check_state("approved", 2)

    def test_sport_withdrawal_restores_original_crm_evidence(self):
        self.start("sport")
        self.move("reviewing")
        before = self.original()
        self.send(self.cancel())
        self.confirm(409)
        body = self.withdraw()
        self.check_state("withdrawn", 2, self.send(body))
        self.assertTrue(self.send(body)["duplicate"])
        self.review(self.decision(), 409)
        self.confirm(200)
        record = self.move("processed")
        self.assertEqual(record.evidence["record"], str(before[-1]["id"]))
        self.assertEqual(self.original(), before)

    def test_rejection_and_late_duplicate_do_not_reopen_or_block_confirmation(self):
        self.start()
        request = self.cancel()
        self.send(request)
        reject = self.decision("reject")
        self.check_state("rejected", 2, self.review(reject))
        counts = self.counts()
        self.assertTrue(self.send(request)["duplicate"])
        self.assertTrue(self.review(reject)["duplicate"])
        self.review(reject | {"reason": "Изменённое основание"}, 409)
        self.review(reject | {"action": "approve"}, 409)
        self.send(self.withdraw(), 409)
        self.assertEqual(self.counts(), counts)
        self.check_state("rejected", 2)
        self.confirm(200)

    def test_expired_quote_still_identifies_submission_but_replaced_quote_never_does(self):
        self.prepare()
        old = self.issue()
        self.offer = old
        self.send(self.cancel(), 409)
        self.offer = self.issue(dict(STAY, check_out="2027-01-04"))
        self.send(accept(self.offer))
        self.now.return_value += timedelta(hours=1)
        self.send(self.cancel() | {"offer_id": old["id"]}, 409)
        self.check_state("pending", 1, self.send(self.cancel()))
        self.review(self.decision() | {"offer_id": old["id"]}, 409)
        self.check_state("approved", 2, self.review(self.decision()))

    def test_equal_price_sibling_and_event_cannot_redirect_cancellation(self):
        self.start()
        second = self.send(command("new_case"))["case_id"]
        other = self.send(command("quote", case_id=second, fields=STAY))["offer"]
        self.assertEqual(other["total"], self.offer["total"])
        self.assertNotEqual(other["id"], self.offer["id"])
        self.send(accept(other) | {"case_id": second, "fields": {"contact": "two@example.invalid"}})
        sibling = self.guest.get(self.path, {"case_id": second}).json()
        request = self.cancel()
        counts = self.counts()
        missing = {k: v for k, v in request.items() if k != "case_id"}
        self.assertTrue(self.send(missing, 409)["selection_required"])
        self.send(request | {"offer_id": other["id"]}, 409)
        self.send(request | {"case_id": second}, 409)
        self.send(request | {"event_id": self.submit["event_id"]}, 409)
        self.assertEqual(self.counts(), counts)
        self.send(request)
        self.send(request | {"case_id": second, "offer_id": other["id"]}, 409)
        self.review(self.decision() | {"event_id": request["event_id"]}, 409)
        self.review(self.decision() | {"offer_id": other["id"]}, 409)
        self.check_state("approved", 2, self.review(self.decision()))
        current = self.guest.get(self.path, {"case_id": second}).json()
        for key in ("fields", "messages", "stage", "aftercare"):
            self.assertEqual(current.get(key), sibling.get(key))
        self.move("reviewing", case_id=second)
        result = self.move("processed", case_id=second)
        self.assertEqual(result.evidence["record"], str(Operation.objects.get(case_id=second).pk))

    def test_authentication_csrf_and_role_checked_even_for_retries(self):
        self.start("sport")
        employee, _ = self.employee("operator")
        request = self.cancel()
        self.send(request, 403, self.admin)
        self.send(request)
        body = self.decision()
        mixed = Client(**self.guest.defaults)
        missing_csrf = Client(enforce_csrf_checks=True)
        for client in mixed, missing_csrf:
            client.cookies.update(self.admin.cookies)
        for client in self.guest, employee, mixed:
            self.review(body, 403, client)
        # CSRF middleware responds before the JSON view.
        self.assertEqual(post(missing_csrf, self.review_url, body).status_code, 403)
        self.check_state("pending", 1)
        self.review(body)
        self.actor.enabled = False
        self.actor.save(update_fields=["enabled"])
        self.review(body, 403)
        self.check_state("approved", 2)

    def test_bad_input_and_stale_decision_do_not_consume_the_event(self):
        self.start()
        request = self.cancel()
        for bad in ({"expected_revision": False}, {"offer_id": "?"}, {"state": "approved"}):
            self.send(request | bad, 400)
        self.send(request | {"expected_revision": 1}, 409)
        self.send(request)
        body = self.decision()
        counts = self.counts()
        for bad in ({"expected_revision": True}, {"reason": " "}, {"offer_id": "?"}):
            self.review(body | bad, 400)
        self.review(body | {"expected_revision": 0}, 409)
        self.review(body | {"offer_id": str(uuid4())}, 409)
        self.assertEqual(self.counts(), counts)
        self.check_state("approved", 2, self.review(body))

    def test_audit_failure_rolls_back_approval_and_receipt_together(self):
        self.start()
        self.send(self.cancel())
        body = self.decision()
        counts = self.counts()
        with patch.object(Audit.objects, "create", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            post(self.admin, self.review_url, body)
        self.assertEqual(self.counts(), counts)
        self.check_state("pending", 1)
        self.check_state("approved", 2, self.review(body))

    def test_uncertain_write_blocks_replacement_until_reconciled(self):
        self.start("sport")
        self.assertEqual(self.external(), "unknown")
        ticket, = self.source.writes
        edit = command("request_change", case_id=self.case_id, offer_id=self.offer["id"],
                       expected_revision=0, fields={"participants": 3})
        self.send(edit, 409)
        self.check_state("none", 0)
        self.source.reply = Result(ticket, "failed", "denied-61")
        self.assertEqual(self.external(), "failed")
        self.assertEqual(self.send(edit)["aftercare"]["state"], "draft")
        self.assertEqual((self.source.writes, self.source.lookups), ([ticket], [ticket]))

    def test_unknown_reservation_must_be_reconciled_before_local_approval(self):
        self.start()
        self.assertEqual(self.external(), "unknown")
        ticket, = self.source.writes
        self.check_state("pending", 1, self.send(self.cancel()))
        body = self.decision()
        self.review(body, 409)
        self.check_state("pending", 1)
        self.source.reply = Result(ticket, "failed", "denied-34")
        self.assertEqual(self.external(), "failed")
        self.check_state("approved", 2, self.review(body))
        self.assertEqual((self.source.writes, self.source.lookups), ([ticket], [ticket]))
        self.assertEqual(Operation.objects.get(pk=ticket.operation).state, "failed")

    def test_late_external_success_prevents_local_cancellation(self):
        self.start("sport")
        self.assertEqual(self.external(), "unknown")
        ticket, = self.source.writes
        self.send(self.cancel())
        self.source.reply = Result(ticket, "succeeded", "sport-34")
        self.assertEqual(self.external(), "succeeded")
        self.review(self.decision(), 409)
        self.check_state("rejected", 2, self.review(self.decision("reject")))
        self.assertEqual((self.source.writes, self.source.lookups), ([ticket], [ticket]))
        op = Operation.objects.get(pk=ticket.operation)
        self.assertEqual((op.state, op.receipt), ("succeeded", "fixture:sport-34"))

    def test_manual_confirmation_survives_requested_and_withdrawn_cancellation(self):
        self.start()
        self.confirm(200)
        confirmation = Operation.objects.values().get(kind="manual_confirm")
        self.send(self.cancel())
        self.review(self.decision(), 409)
        self.check_state("withdrawn", 2, self.send(self.withdraw()))
        self.assertEqual(Operation.objects.values().get(kind="manual_confirm"), confirmation)

    def test_concurrent_duplicate_then_approval_before_withdrawal(self):
        self.start()
        body = self.cancel()
        first, replay = self.race(self.request(body), self.request(body))
        self.assertTrue(replay["duplicate"])
        self.check_state("pending", 1, first)
        approval = self.request(self.decision(), staff=True, url=self.review_url)
        winner, _ = self.race(approval, self.request(self.withdraw()), "stale_revision")
        self.check_state("approved", 2, winner)
        self.confirm(409)

    def test_withdrawal_before_approval_cannot_be_overruled_by_waiting_admin(self):
        self.start("sport")
        self.send(self.cancel())
        approval = self.request(self.decision(), staff=True, url=self.review_url)
        winner, _ = self.race(self.request(self.withdraw()), approval, "stale_revision")
        self.check_state("withdrawn", 2, winner)
        self.confirm(200)
