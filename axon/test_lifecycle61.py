"""§3.2.1–6. A model reference is not proof of a current sale."""
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Case, Operation
from .test_api import BASE, accept, command, post
from .test_changes34 import STAY
from .test_deal_commands import DealLab, move
from .test_guard35 import read


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class RequestHistory(DealLab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.offer = self.issue(STAY)
        self.parent = self.send(accept(self.offer))["case_id"]
        self.scope = dict(case_id=self.parent, offer_id=self.offer["id"])
        self.edit = command("request_change", **self.scope, expected_revision=0,
                            fields={"check_out": "2027-03-08"})

    def decide(self, revision, action="approve"):
        response = post(self.admin, f"{BASE}/cases/{self.parent}/aftercare",
                        command(action, offer_id=self.offer["id"], expected_revision=revision,
                                reason="Синтетическая проверка изменения"))
        self.assertEqual(response.status_code, 200, response.content)

    def ask(self, ref, text="Какая итоговая сумма?", **scope):
        self.model.return_value = read("consult", ref)
        result = self.send(command("message", text=text, **scope))
        self.assertEqual((result["mode"], result["proposal"]), ("auto", None))
        return result["reply"]

    def test_cancelled_request_cannot_be_quoted_even_if_the_model_picks_an_amount(self):
        self.send(command("request_cancel", **self.scope, expected_revision=0))
        self.assertIn("на рассмотрении", self.ask("total:1"))
        self.decide(1)
        for ref in ("status:1", "total:1", "terms:1"):
            reply = self.ask(ref)
            self.assertIn("отменил", reply)
            self.assertIn("списание", reply)
            self.assertNotIn("KGS", reply)
        self.model.side_effect = [read("consult", "status:1"), read("consult", "total:1")]
        self.assertIn("отменил", self.ask("status:1", "А заявка отменена, платить нужно?"))
        self.assertEqual(Operation.objects.count(), 1)

    def test_replacement_preserves_receipts_without_showing_the_old_bill(self):
        child = self.send(self.edit)["replacement"]
        self.send(accept(child["offer"]) | {"case_id": child["case_id"]})
        self.assertIn("на рассмотрении", self.ask("total:2"))
        self.decide(2)
        self.assertIn("заменили", self.ask("total:1"))
        updated = self.ask("total:2")
        self.assertIn("15000", updated.replace(" ", "").replace("\xa0", ""))
        self.assertNotIn("№", updated)
        packet = json.loads(json.loads(self.model.call_args.args[0])["input"])
        self.assertEqual(packet["cases"][0]["replaced_by"], 2)
        self.assertNotIn(self.parent, str(packet))
        reply = self.ask("status:1", case_id=child["case_id"])
        selected = json.loads(json.loads(self.model.call_args.args[0])["input"])
        self.assertNotIn("replaced_by", str(selected))
        self.assertNotIn("заменили", reply)
        self.assertEqual(Operation.objects.count(), 2)

    def test_abandoned_draft_is_not_a_second_active_request(self):
        self.send(self.edit)
        self.send(command("withdraw_request", **self.scope, expected_revision=1))
        self.assertIn("10000", self.ask("total:1").replace(" ", "").replace("\xa0", ""))
        self.assertEqual(Operation.objects.count(), 1)

    def test_closed_deal_blocks_direct_actions_and_stale_proposals(self):
        self.model.return_value = read("cancel", 1)
        event = command("message", text="Прошу отменить")
        proposal = self.send(event)["proposal"]
        self.case.refresh_from_db()
        self.change(move("lost", reason="Отказ клиента", expected_case_revision=self.case.revision))
        self.send(command("confirm_intent", proposal_id=proposal["id"], case_id=self.parent), 409)
        self.send(self.edit, 409)
        self.send(command("request_cancel", **self.scope, expected_revision=0), 409)
        result = self.send(command("message", text="Отмените ещё раз"))
        self.assertIsNone(result["proposal"])
        self.assertIn("закрыл", result["reply"])
        self.assertFalse(Aftercare.objects.exists())
        self.assertEqual(Case.objects.filter(conversation_id=self.case.conversation_id).count(), 1)

    def pending_withdrawal(self):
        self.model.return_value = read("withdraw", 1)
        result = self.send(command("message", text="Нет, оставьте как было"))
        self.assertIn("Отозвать", result["reply"])
        self.assertNotIn("№", result["reply"])
        proposal = result["proposal"]
        self.assertEqual(proposal["action"], "withdraw_request")
        self.assertEqual(Aftercare.objects.order_by("-revision").first().state, "pending")
        return command("confirm_intent", case_id=self.parent, proposal_id=proposal["id"])

    def test_withdrawal_requires_fresh_consent_and_replays_once(self):
        self.send(command("request_cancel", **self.scope, expected_revision=0))
        self.model.return_value = read("keep")
        result = self.send(command("message", text="Ладно"))
        self.assertIn("на рассмотрении", result["reply"])
        self.assertIsNone(result["proposal"])
        event = self.pending_withdrawal()
        self.assertEqual(self.send(event)["aftercare"]["state"], "withdrawn")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(Aftercare.objects.count(), 2)
        self.assertEqual(Operation.objects.count(), 1)
        self.assertIsNone(self.send(command("message", text="Повторить"))["proposal"])

    def test_staff_decision_invalidates_withdrawal(self):
        self.send(command("request_cancel", **self.scope, expected_revision=0))
        event = self.pending_withdrawal()
        self.decide(1)
        self.send(event, 409)
        self.assertEqual(Aftercare.objects.order_by("-revision").first().state, "approved")

    def test_withdrawal_of_revision_restores_the_original_amount(self):
        child = self.send(self.edit)["replacement"]
        self.send(accept(child["offer"]) | {"case_id": child["case_id"]})
        self.send(self.pending_withdrawal())
        self.assertIn("10000", self.ask("total:1").replace(" ", "").replace("\xa0", ""))
        self.assertIn("отозван", self.ask("status:2"))
