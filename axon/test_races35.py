"""3.1.1, 3.2.1–6. A web suggestion never authorizes its own CRM operation."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.http import JsonResponse
from django.test import TransactionTestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Audit, Case, CaseEvent, Conversation, Message, Operation, Outbox
from .test_api import Lab, STAY, accept, command, post
from .test_model_transport import answer, response
from .test_races33 import ConsentRaces


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ProposalRaces(Lab, TransactionTestCase):
    request = ConsentRaces.request
    race = ConsentRaces.race

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.transport = self.enterContext(patch.object(
            openai_provider, "_post", return_value=response(answer(intent="cancel", ask="1", changes=[]))))
        self.offer = self.issue()
        self.case_id = self.send(accept(self.offer))["case_id"]
        self.original = Operation.objects.values().get()

    def propose(self, **scope):
        self.message = command("message", text="Отмените, пожалуйста, заявку №1.", **scope)
        result = self.send(self.message)
        self.assertEqual((result["intent"], result["mode"]), ("cancel", "auto"))
        proposal = result["proposal"]
        self.assertEqual((proposal["case_id"], proposal["case_number"]), (self.case_id, 1))
        self.assertFalse(Aftercare.objects.exists())
        self.assertEqual(Operation.objects.values().get(case_id=self.case_id), self.original)
        return command("confirm_intent", case_id=self.case_id, proposal_id=proposal["id"])

    @staticmethod
    def snapshot():
        return {table.__name__: list(table.objects.order_by("pk").values())
                for table in (Conversation, Case, CaseEvent, Message, Operation, Aftercare, Audit, Outbox)}

    def assert_pending(self):
        entry = Aftercare.objects.get()
        self.assertEqual((str(entry.case_id), str(entry.offer_id), entry.state, entry.revision,
                          entry.replacement_id, entry.actor_id),
                         (self.case_id, self.offer["id"], "pending", 1, None, None))
        self.assertEqual(Operation.objects.values().get(), self.original)
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)

    def test_replay_after_withdrawal_cannot_reopen_request(self):
        body = self.propose()
        before = self.snapshot()
        self.transport.reset_mock()
        self.assertTrue(self.send(self.message)["duplicate"])
        self.send(self.message | {"text": "Передумал."}, 409)
        self.send(body | {"event_id": self.message["event_id"]}, 409)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.send(body)["duplicate"])
        self.assert_pending()
        self.send(command("withdraw_request", case_id=self.case_id, offer_id=self.offer["id"],
                          expected_revision=1))
        self.now.return_value += timedelta(minutes=15)
        before = self.snapshot()
        self.assertTrue(self.send(body)["duplicate"])
        self.send(body | {"proposal_id": str(uuid4())}, 409)
        self.assertEqual(self.snapshot(), before)
        self.transport.assert_not_called()

    def test_only_guest_can_confirm_and_cannot_replace_parameters(self):
        body = self.propose(case_id=self.case_id)
        before = self.snapshot()
        self.send(body, 403, self.admin)
        for extra in ({"fields": {"rooms": 3}}, {"offer_id": self.offer["id"]},
                      {"expected_revision": 0}, {"reuse_contact": True}):
            self.send(body | extra, 400)
        self.send(body | {"proposal_id": str(uuid4())}, 409)
        self.assertEqual(self.snapshot(), before)
        self.send(body)
        self.send(body, 403, self.admin)
        self.assert_pending()

    def test_equal_price_sibling_cannot_use_proposal(self):
        other = self.send(command("new_case"))["case_id"]
        offer = self.send(command("quote", case_id=other, fields=STAY))["offer"]
        self.assertEqual(offer["total"], self.offer["total"])
        self.send(accept(offer) | {"case_id": other})
        body = self.propose(case_id=self.case_id)
        before = self.snapshot()
        self.send(body | {"case_id": other}, 409)
        self.assertEqual(self.snapshot(), before)
        self.send(body)
        self.assertEqual(str(Aftercare.objects.get().case_id), self.case_id)

    def test_keep_revokes_suggestion_without_handoff(self):
        body = self.propose()
        self.transport.return_value = response(answer(intent="keep", ask="", changes=[]))
        result = self.send(command("message", text="Нет, ничего не отменяйте, оставьте как есть."))
        self.assertEqual((result["mode"], result["proposal"]), ("auto", None))
        self.send(body, 409)
        self.assertFalse(Aftercare.objects.exists())
        self.assertEqual(Operation.objects.values().get(), self.original)

    def test_return_to_original_state_does_not_restore_suggestion(self):
        body = self.propose()
        for revision, action in enumerate(("request_cancel", "withdraw_request")):
            self.send(command(action, case_id=self.case_id, offer_id=self.offer["id"],
                              expected_revision=revision))
        before = self.snapshot()
        self.send(body, 409)
        self.assertEqual(self.snapshot(), before)

    def test_human_takeover_invalidates_suggestion(self):
        body = self.propose()
        self.send(command("handoff"))
        operator, _ = self.employee("operator")
        self.assertEqual(self.send(command("take"), client=operator)["mode"], "human")
        before = self.snapshot()
        self.send(body, 409)
        self.assertEqual(self.snapshot(), before)

    def test_suggestion_expires_at_five_minutes(self):
        body = self.propose()
        before = self.snapshot()
        self.now.return_value += timedelta(minutes=5)
        self.send(body, 409)
        self.now.return_value += timedelta(minutes=10)
        self.send(body, 409)
        self.assertEqual(self.snapshot(), before)

    def test_concurrent_replay_just_before_expiry_has_one_effect(self):
        body = self.propose()
        self.now.return_value += timedelta(seconds=299)
        first, replay = self.race(self.request(body), self.request(body))
        self.assertFalse(first["duplicate"])
        self.assertTrue(replay["duplicate"])
        self.assert_pending()

    def test_concurrent_distinct_events_cannot_consume_same_proposal_twice(self):
        body = self.propose()
        other = self.request(body | {"event_id": str(uuid4())})
        # The lock harness normally requires an exact domain error. Either a stale
        # proposal or the winning request's newer revision is a valid conflict.
        first, second = self.race(self.request(body), lambda: JsonResponse({"status": other().status_code}))
        self.assertFalse(first["duplicate"])
        self.assertEqual(second["status"], 409)
        self.assert_pending()

    def test_receipt_failure_rolls_back_request_and_preserves_suggestion(self):
        body = self.propose()
        before = self.snapshot()
        with patch.object(Outbox.objects, "create", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            post(self.guest, self.path, body)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.send(body)["duplicate"])
        self.assert_pending()
