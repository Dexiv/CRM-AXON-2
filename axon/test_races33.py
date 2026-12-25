"""3.1.1–3.1.2, 3.2.2–3.2.6. Ordered PostgreSQL races on synthetic offers and CRM."""
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta
import json
from time import monotonic, sleep

from django.db import connection, connections, transaction
from django.test import RequestFactory, TransactionTestCase, override_settings
from django.urls import resolve

from .models import Audit, Case, CaseEvent, Channel, ChannelThread, DealTransition, Message, Operation, Outbox
from .test_api import BASE, Lab, STAY, accept, command, post
from .test_deal_commands import deal_url, move, pipeline


class ConsentRaces(Lab):
    def setUp(self):
        super().setUp()
        self.profile = f"{BASE}/profiles/{self.code}"
        cfg = self.admin.get(self.profile).json()["config"]
        self.edit("save", 2, config={**cfg, "pipeline": pipeline()})
        self.edit("publish", 3)
        self.open(self.code)
        self.offer = self.issue(self.fields)
        self.consent = accept(self.offer)
        self.case = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
        self.chat = self.case.conversation
        self.deal = deal_url(self.case.pk)

    def edit(self, action, revision, **extra):
        response = post(self.admin, self.profile, dict(action=action, revision=revision, **extra))
        self.assertEqual(response.status_code, 200, response.content)

    def request(self, body, *, staff=False, url=None):
        # Invoke the same decorated views inside a controllable outer transaction.
        path = url or self.path
        request = RequestFactory(**({} if staff else self.guest.defaults)).post(
            path, body, content_type="application/json")
        if staff:
            request.user = self.actor.user
        match = resolve(path)
        return lambda: match.func(request, **match.kwargs)

    def race(self, first, second, error=None):
        pid = Future()

        def compete():
            try:
                connection.ensure_connection()
                pid.set_result(connection.connection.info.backend_pid)
                return second()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic(), connection.cursor() as cursor:
                winner = first()
                self.assertEqual(winner.status_code, 200, winner.content)
                waiting = pool.submit(compete)
                backend = pid.result(timeout=10)
                deadline = monotonic() + 10
                # Commit only once PostgreSQL confirms a real conflicting lock.
                while True:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [backend])
                    if cursor.fetchone()[0]:
                        break
                    if waiting.done():
                        self.fail(f"Second request did not wait: {waiting.result().content!r}")
                    self.assertLess(monotonic(), deadline, "No lock conflict observed")
                    sleep(0.01)
            result = waiting.result(timeout=10)
        self.assertEqual(result.status_code, 409 if error else 200, result.content)
        body = json.loads(result.content)
        if error:
            self.assertEqual(body["error"], error)
        return json.loads(winner.content), body

    def assert_unsubmitted(self):
        self.case.refresh_from_db()
        self.assertNotIn("contact", self.case.fields)
        self.assertEqual(self.case.conversation.customer.contacts, {})
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        self.assertFalse(Outbox.objects.filter(payload__action="accept").exists())

    def assert_submitted(self, offer):
        op = Operation.objects.get()
        self.assertEqual((op.case_id, str(op.offer_id), op.state, op.receipt),
                         (self.case.pk, offer["id"], "succeeded", str(self.case.pk)))
        consent = CaseEvent.objects.get(kind="consent")
        self.assertEqual((consent.case_id, consent.payload), (self.case.pk, {"offer_id": offer["id"]}))
        receipt = Outbox.objects.get(payload__action="accept")
        self.assertEqual((receipt.event_key, receipt.payload["case"]), (op.action_key, str(self.case.pk)))
        self.assertEqual(Audit.objects.get(payload__action="accept").payload["event"], receipt.payload["event"])
        self.case.refresh_from_db()
        self.assertEqual(self.case.stage, "requested")
        self.assertEqual(self.case.conversation.customer.contacts, self.consent["fields"])

    def test_correction_before_consent_requires_new_offer(self):
        updated, _ = self.race(self.request(command("quote", fields=self.correction)),
                               self.request(self.consent), "offer_expired_or_replaced")
        self.assertNotEqual(updated["offer"]["total"], self.offer["total"])
        self.assert_unsubmitted()
        self.assertEqual(self.case.fields, {**self.fields, **self.correction})
        self.send(accept(updated["offer"]))
        self.assert_submitted(updated["offer"])

    def test_simultaneous_corrections_restoring_price_do_not_revive_original(self):
        restore = {key: self.fields[key] for key in self.correction}
        first, last = self.race(self.request(command("quote", fields=self.correction)),
                                self.request(command("quote", fields=restore)))
        self.assertEqual(last["offer"]["total"], self.offer["total"])
        self.assertGreater(last["revision"], first["revision"])
        for stale in self.offer, first["offer"]:
            self.assertEqual(self.send(accept(stale), 409)["error"], "offer_expired_or_replaced")
        self.assert_unsubmitted()
        self.assertEqual(self.case.fields, self.fields)
        self.send(accept(last["offer"]))
        self.assert_submitted(last["offer"])

    def test_consent_before_correction_preserves_original_request(self):
        self.race(self.request(self.consent), self.request(command("quote", fields=self.correction)),
                  "automation_stopped")
        self.assert_submitted(self.offer)
        self.assertEqual(self.case.fields, {**self.fields, **self.consent["fields"]})
        self.assertEqual(Message.objects.filter(conversation=self.chat).count(), 4)

    def test_same_consent_and_conflicting_replay(self):
        original, replay = self.race(self.request(self.consent), self.request(self.consent))
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["revision"], original["revision"])
        changed = {**self.consent, "fields": {"contact": "other@example.invalid"}}
        self.assertEqual(self.send(changed, 409)["error"], "event_collision")
        self.assert_submitted(self.offer)
        self.assertEqual(Message.objects.filter(conversation=self.chat).count(), 4)

    def test_identical_customer_name_and_price_cannot_redirect_consent(self):
        original_guest, original_path = self.guest, self.path
        self.open(self.code)
        other = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
        self.assertEqual(self.chat.customer.name, other.conversation.customer.name)
        self.assertNotEqual(self.chat.customer_id, other.conversation.customer_id)
        quoted, _ = self.race(self.request(command("quote", fields=self.fields)),
                              self.request(self.consent), "offer_expired_or_replaced")
        twin = quoted["offer"]
        self.assertEqual(twin["total"], self.offer["total"])
        self.assertNotEqual(twin["id"], self.offer["id"])
        self.assert_unsubmitted()
        self.send({**self.consent, "case_id": str(self.case.pk)}, 404)
        self.assertEqual(post(original_guest, self.path, accept(twin)).status_code, 403)
        self.assertEqual(post(self.guest, original_path, self.consent).status_code, 403)
        self.send(accept(twin))
        self.assertEqual(Operation.objects.get().case_id, other.pk)
        self.case.refresh_from_db()
        self.assertEqual(self.case.conversation.customer.contacts, {})
        self.assertTrue(self.admin.get(deal_url(other.pk)).json()["submission_verified"])
        self.assertFalse(self.admin.get(self.deal).json()["submission_verified"])

    def test_republication_invalidates_consent_waiting_for_price_check(self):
        self.race(self.request(dict(action="publish", revision=4), staff=True, url=self.profile),
                  self.request(self.consent), "recheck_required")
        self.assert_unsubmitted()
        self.assertIsNone(self.guest.get(self.path).json()["offer"])

    def test_handoff_before_consent_gives_control_to_staff(self):
        self.race(self.request(command("handoff")), self.request(self.consent), "automation_stopped")
        self.send(command("take"), client=self.admin)
        self.assert_unsubmitted()
        self.assertEqual(self.case.assignee_id, self.actor.pk)
        self.assertEqual(self.case.conversation.mode, "human")
        self.assertIsNone(self.guest.get(self.path).json()["offer"])

    def test_loss_before_consent_flags_deal_for_review(self):
        loss = move("lost", reason="Нет ответа", expected_case_revision=self.case.revision)
        self.race(self.request(loss, staff=True, url=self.deal), self.request(self.consent))
        self.assert_submitted(self.offer)
        state = self.admin.get(self.deal).json()
        self.assertEqual((state["stage"], state["review_required"]), ("lost", "submission_after_loss"))
        self.assertTrue(state["submission_verified"])
        self.assertEqual(DealTransition.objects.get().target, "lost")

    def test_consent_blocks_stale_loss_and_supplies_proof_for_completion(self):
        loss = move("lost", reason="Нет ответа", expected_case_revision=self.case.revision)
        self.race(self.request(self.consent), self.request(loss, staff=True, url=self.deal), "stale_revision")
        self.assert_submitted(self.offer)
        for revision, stage in enumerate(("review", "done")):
            decision = move(stage, expected_revision=revision, expected_case_revision=self.case.revision)
            response = post(self.admin, self.deal, decision)
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(DealTransition.objects.get(target="done").evidence["record"],
                         str(Operation.objects.get().pk))

    def attach_thread(self):
        # A synthetic channel link exercises closure without sending fixture prices.
        channel = Channel.objects.create(tenant=self.org, account="100", provider="telegram",
                                         profile=self.chat.version.profile)
        return ChannelThread.objects.create(tenant=self.org, channel=channel, conversation=self.chat,
                                            sender="synthetic")

    def close_command(self):
        return command("close", expected_seq=Message.objects.filter(conversation=self.chat).latest("seq").seq)

    def test_close_hides_live_offer_and_rejects_waiting_consent(self):
        self.attach_thread()
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], self.offer["id"])
        self.race(self.request(self.close_command(), staff=True), self.request(self.consent), "thread_closed")
        for client in self.guest, self.admin:
            view = client.get(self.path).json()
            self.assertIsNotNone(view["closed_at"])
            self.assertIsNone(view["offer"])
        self.assert_unsubmitted()

    def test_pending_and_unknown_block_close_until_reconciliation(self):
        submitted = self.send(self.consent)
        thread = self.attach_thread()
        reservation = Operation.objects.create(tenant=self.org, case=self.case, offer_id=self.offer["id"],
                                               kind="reserve", state="pending", action_key="synthetic")
        close = self.close_command()
        self.assertEqual(self.send(close, 409, self.admin)["error"], "operation_unresolved")
        revision = submitted["revision"]
        confirmation = f"{BASE}/cases/{self.case.pk}/confirmation"
        target = dict(offer_id=self.offer["id"], operation_id=str(reservation.pk), expected_case_revision=revision)
        self.now.return_value += timedelta(minutes=15)
        stalled = command("mark_unknown", **target, expected_deal_revision=0, reason="Нет квитанции")
        self.race(self.request(stalled, staff=True, url=confirmation),
                  self.request(close, staff=True), "operation_unresolved")
        reservation.refresh_from_db()
        self.assertEqual(reservation.state, "unknown")
        review = move("review", expected_case_revision=revision)
        self.race(self.request(review, staff=True, url=self.deal),
                  self.request(close, staff=True), "operation_unresolved")
        done = move("done", expected_revision=1, expected_case_revision=revision)
        blocked = post(self.admin, self.deal, done)
        self.assertEqual((blocked.status_code, blocked.json()["error"]), (409, "operation_unresolved"))
        thread.refresh_from_db()
        self.assertIsNone(thread.closed_at)
        self.assertFalse(Outbox.objects.filter(payload__action="close").exists())
        resolution = command("resolve", **target, expected_deal_revision=1,
                             outcome="succeeded", reference="synthetic-33", reason="Сверка с источником")
        result = post(self.admin, confirmation, resolution)
        self.assertEqual(result.status_code, 200, result.content)
        self.race(self.request(done, staff=True, url=self.deal), self.request(close, staff=True))
        thread.refresh_from_db()
        self.assertIsNotNone(thread.closed_at)
        self.assertEqual(DealTransition.objects.get(target="done").evidence["record"], submitted["operation"])
        self.assertEqual(Operation.objects.count(), 2)
        confirmed = Operation.objects.get(kind="reserve")
        self.assertEqual((confirmed.pk, confirmed.state), (reservation.pk, "succeeded"))

    def test_takeover_invalidates_concurrent_close_then_close_blocks_late_reply(self):
        self.send(command("handoff"))
        thread = self.attach_thread()
        self.race(self.request(command("take"), staff=True),
                  self.request(self.close_command(), staff=True), "stale_history")
        self.race(self.request(self.close_command(), staff=True),
                  self.request(command("reply", text="Поздний ответ"), staff=True), "thread_closed")
        thread.refresh_from_db()
        self.assertIsNotNone(thread.closed_at)
        self.assertEqual(thread.closed_by_id, self.actor.pk)
        self.assertEqual(Outbox.objects.filter(payload__action="close").count(), 1)
        self.assertFalse(Message.objects.filter(author="employee").exists())
        self.assert_unsubmitted()


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class HotelRaces(ConsentRaces, TransactionTestCase):
    code = "hotel"
    fields = STAY
    correction = {"check_out": "2027-01-04"}


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SportRaces(ConsentRaces, TransactionTestCase):
    code = "sport"
    fields = {"kind": "class", "service": "yoga", "session_id": "slot-1", "participants": 2}
    correction = {"participants": 1}
