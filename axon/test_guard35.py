"""3.2.1–5. Guard the two-phase boundary even when a provider is wrong or slow."""
import json
import os
from datetime import timedelta
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Audit, Case, Operation, RequestReading
from .test_api import Lab, accept, command
from .test_changes34 import STAY
from .test_model_transport import answer, change, response


def read(intent, target="", changes=None):
    return response(answer(intent, changes or [], str(target)))


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class ProtectedActions(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider,"_post"))
        self.model.return_value = read("cancel",1)
        self.offer = self.issue(STAY)
        self.parent = self.send(accept(self.offer))["case_id"]
        self.ask = command("message", text="Отмените мою заявку")
        self.before = Case.objects.get(pk=self.parent).fields

    def check(self):
        self.assertEqual(Case.objects.get(pk=self.parent).fields, self.before)
        self.assertEqual(Operation.objects.count(),1)
        self.assertFalse(Aftercare.objects.exists())

    def test_unpredictable_proposal_bound_to_latest_read_and_recovered_on_reconnect(self):
        preview = self.send(self.ask)["proposal"]
        self.assertNotEqual(preview["id"], self.ask["event_id"])
        self.assertEqual(self.guest.get(self.path).json()["proposal"], preview)
        self.send(command("confirm_intent", proposal_id=self.ask["event_id"], case_id=self.parent),409)
        self.assertEqual(self.send(self.ask)["proposal"],preview)
        self.assertEqual(self.model.call_count,2)
        self.check()

    def test_disagreement_between_reads_does_not_pick_a_target(self):
        self.model.side_effect = [read("cancel",1), read("keep")]
        result = self.send(self.ask)
        self.assertEqual((result["mode"], result["intent"], result["proposal"]), ("auto","clarify",None))
        self.check()

    def test_changed_contact_attempt_cannot_cross_the_wire_or_be_carried_forward(self):
        secret = "sample@example.invalid"
        result = self.send(command("message", text="Отменить для " + secret))
        self.model.assert_not_called()
        self.assertEqual(result["intent"],"clarify")
        self.send(self.ask)
        for call in self.model.call_args_list:
            self.assertNotIn(secret, call.args[0].decode())
        self.assertNotIn(secret,str(list(Audit.objects.values_list("payload",flat=True))))
        self.check()

    def test_malformed_or_unverifiable_model_values_fail_closed(self):
        for field, value, evidence in (("contact","sample","отмена"), ("adults","50000","отмена"),
                                       ("adults","3","not in the message"), ("rooms","2","")):
            self.model.reset_mock()
            self.model.return_value = read("change",1,[change(field,value,evidence)])
            result = self.send(command("message",text="отмена"))
            self.assertEqual(result["intent"],"clarify")
            self.assertIsNone(result["proposal"])
            self.assertLessEqual(self.model.call_count,3)
            self.check()

    def test_invalid_period_is_not_offered(self):
        text = "Перенесите выезд на 2027-03-04"
        self.model.return_value = read("change",1,[change("check_out","2027-03-04",text)])
        result = self.send(command("message",text=text))
        self.assertEqual((result["intent"],result["proposal"]), ("clarify",None))
        self.check()

    def test_short_target_answer_uses_unresolved_message_without_crossing_scopes(self):
        other = self.send(command("new_case"))["case_id"]
        quote = self.send(command("quote",case_id=other,fields=STAY))["offer"]
        self.send(accept(quote) | {"case_id":other})
        self.model.return_value = read("clarify")
        self.send(self.ask)
        self.model.return_value = read("cancel",2)
        result = self.send(command("message",text="Экинчисин"))
        packet = json.loads(json.loads(self.model.call_args.args[0])["input"])
        self.assertEqual(packet["previous"], self.ask["text"])
        self.assertEqual(result["proposal"]["case_id"],other)
        self.assertFalse(Aftercare.objects.exists())
        self.model.return_value = read("cancel",1)
        blocked = self.send(command("message",case_id=other,text="Первую"))
        self.assertIsNone(blocked["proposal"])
        self.assertEqual(blocked["mode"],"auto")
        self.assertFalse(Aftercare.objects.exists())

    def test_late_result_during_takeover_remains_readable_without_an_action(self):
        def takeover(*args):
            if self.model.call_count == 1:
                self.send(command("handoff"))
            return read("cancel",1)
        self.model.side_effect = takeover
        self.send(self.ask,409)
        view = self.admin.get(self.path).json()
        self.assertIsNone(view["proposal"])
        self.assertEqual(view["followup"][-1]["text"],self.ask["text"])
        self.assertEqual(view["mode"],"waiting")
        self.check()

    def test_two_clarifications_keep_the_selected_scope_through_language_switch(self):
        other = self.send(command("new_case"))["case_id"]
        quote = self.send(command("quote",case_id=other,fields=STAY))["offer"]
        self.send(accept(quote) | {"case_id":other})
        self.model.return_value = read("clarify")
        self.send(self.ask | {"case_id":other})
        self.send(command("message",text="The other one"))
        self.model.return_value = read("cancel",2)
        reply = self.send(command("message",text="Вторую"))
        packet = json.loads(json.loads(self.model.call_args.args[0])["input"])
        self.assertEqual(packet["selected"],2)
        self.assertEqual(packet["previous"],self.ask["text"] + "\nThe other one")
        self.assertEqual(reply["proposal"]["case_id"],other)
        self.assertFalse(Aftercare.objects.exists())

    def test_active_request_does_not_trigger_a_second_offer_or_lose_its_target(self):
        self.send(command("request_cancel", case_id=self.parent, offer_id=self.offer["id"],
                          expected_revision=0))
        result = self.send(self.ask)
        self.assertIsNone(result["proposal"])
        self.assertNotIn("№",result["reply"])
        self.assertIn("нельзя изменить",result["reply"])
        self.assertNotIn("?", result["reply"])
        self.assertEqual(Aftercare.objects.count(),1)

    def test_transport_failure_is_distinct_from_a_request_for_staff(self):
        self.model.side_effect = TimeoutError("provider detail must not reach the transcript")
        result = self.send(self.ask)
        self.assertEqual(result["mode"],"waiting")
        self.assertIsNone(result["proposal"])
        audit = Audit.objects.get(topic="intent.read")
        self.assertEqual(audit.payload["reason"],"provider_error")
        self.assertNotIn("provider detail",str(self.admin.get(self.path).json()))
        self.check()

    def test_interrupted_read_recovers_on_replay_without_calling_model_again(self):
        with patch("axon.followup.PendingReading.resolve", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.send(self.ask)
        self.send(self.ask,409)
        self.now.return_value += timedelta(seconds=60)
        result = self.send(self.ask)
        self.assertEqual(result["mode"],"waiting")
        self.assertIsNone(result["proposal"])
        self.assertTrue(self.send(self.ask)["duplicate"])
        self.model.assert_not_called()
        self.check()

    def test_declined_old_action_does_not_revive_after_newer_text(self):
        old = self.send(self.ask)
        self.model.return_value = read("keep")
        self.send(command("message",text="Оставьте всё как есть"))
        self.assertIsNone(self.send(self.ask)["proposal"])
        self.assertIsNone(self.guest.get(self.path).json()["proposal"])
        self.send(command("confirm_intent",case_id=self.parent,proposal_id=old["proposal"]["id"]),409)
        self.check()

    def test_postgres_protects_the_original_statement_from_rewrites(self):
        self.send(self.ask)
        with self.assertRaises(IntegrityError), transaction.atomic():
            RequestReading.objects.update(body="new text")
        with self.assertRaises(IntegrityError), transaction.atomic():
            RequestReading.objects.all().delete()
        self.assertEqual(RequestReading.objects.get().body, self.ask["text"])
