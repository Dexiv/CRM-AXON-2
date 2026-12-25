"""3.2.1–5. Read-only detours must not redirect or authorize a pending operation."""
from datetime import timedelta
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

# Import before the per-test _post mock. Otherwise a fresh Windows test
# worker can cache the mock in the pilot transport for unrelated tests.
from tools.pilot_meter import envelope

from .core import openai_provider, post_intent
from .models import Aftercare, Audit, Case, CaseEvent, Offer, Operation
from .test_api import Lab, accept, command
from .test_changes34 import LESSON
from .test_guard35 import read
from .test_model_transport import change


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class Consultation(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.open("sport")
        self.first = self.send(accept(self.issue(LESSON)))["case_id"]
        self.second = self.send(command("new_case"))["case_id"]
        offer = self.send(command("quote", case_id=self.second,
                          fields=dict(kind="membership", service="yoga", participants=3)))["offer"]
        self.offer = offer["id"]
        self.send(accept(offer) | {"case_id": self.second})

    @staticmethod
    def state():
        return [list(table.objects.order_by("pk").values())
                for table in (Case, CaseEvent, Offer, Operation, Aftercare)]

    def ask(self, text, result, other=None, **data):
        before = self.state()
        self.model.reset_mock(side_effect=True)
        self.model.side_effect = [result, other or result]
        self.event = command("message", text=text, **data)
        answer = self.send(self.event)
        self.assertEqual(answer["mode"], "auto")
        self.assertEqual(self.state(), before)
        self.packet = json.loads(json.loads(self.model.call_args.args[0])["input"])
        self.audit = Audit.objects.get(topic="intent.read", payload__event=self.event["event_id"]).payload
        return answer

    def test_bound_total_and_duplicate(self):
        answer = self.ask("Сколько вышло за абонементы?", read("consult","total:2"))
        self.assertIn("9 000 KGS", answer["reply"])
        self.assertIn("Демо", answer["reply"])
        self.assertEqual(self.audit["source"]["offer"], self.offer)
        self.assertEqual(self.audit["case"], self.second)
        self.assertNotIn(self.offer, str(self.packet))
        self.assertNotIn("9000", str(self.packet))
        self.assertIsNone(answer["proposal"])
        self.assertTrue(self.send(self.event)["duplicate"])
        self.assertEqual(self.model.call_count, 2)

    def test_aside_is_not_a_selection_or_edit_operand(self):
        text = "Добавьте ещё 2 участников в одну из заявок."
        self.ask(text, read("clarify"))
        answer = self.ask("А сколько занятий у №2?", read("aside","terms:2"))
        self.assertIn("8 занятий на участника", answer["reply"])
        self.assertTrue(self.audit["resume"])
        answer = self.ask("№1", read("change",1,[change("participants","+2N",text)]))
        self.assertEqual(self.packet["previous"], text)
        self.assertIsNone(self.packet["selected"])
        self.assertEqual(answer["proposal"]["fields"], {"participants":4})
        self.assertEqual(answer["proposal"]["case_id"], self.first)

    def test_aside_keeps_original_deadline(self):
        now = timezone.now()
        with patch("django.utils.timezone.now", return_value=now):
            self.ask("Одну заявку отмените", read("clarify"))
        with patch("django.utils.timezone.now", return_value=now+timedelta(seconds=290)):
            self.ask("А какой штраф?", read("aside","cancel_terms:ru"))
        with patch("django.utils.timezone.now", return_value=now+timedelta(seconds=300)):
            self.ask("№1", read("clarify"))
            self.assertIsNone(self.packet["previous"])

    def test_withdrawal_stops_resumption(self):
        self.ask("Одну заявку отмените", read("clarify"))
        self.ask("А какой штраф?", read("aside","cancel_terms:ru"))
        self.ask("Передумал", read("keep"))
        self.ask("№1", read("clarify"))
        self.assertIsNone(self.packet["previous"])

    def test_interruption_and_last_explicit_total_win(self):
        text = "One of my two requests needs one more participant. Please add one."
        self.ask(text, read("clarify"))
        self.ask("Сколько занятий у каждого?", read("aside","terms:2"))
        update = "К разовому, но нас будет четверо."
        result = self.ask(update, read("change",1,[change("participants","4",update)]))
        self.assertEqual(self.packet["previous"],text)
        self.assertEqual(result["proposal"]["fields"],{"participants":4})
        self.assertEqual(result["proposal"]["case_id"],self.first)
        self.assertNotIn("8 занятий",json.dumps(self.packet,ensure_ascii=False))

    def test_no_revival_after_withdrawal_during_aside(self):
        self.ask("Add one more to one request",read("clarify"))
        self.ask("А сколько занятий?",read("aside","terms:2"))
        self.ask("Оставим всё как есть.",read("keep"))
        reply=self.ask("№1",read("clarify"))
        self.assertIsNone(self.packet["previous"])
        self.assertIsNone(reply["proposal"])

    def test_voice_cannot_decide_whether_to_edit(self):
        def reading(target,voice):
            return envelope(dict(intent="change",ask=target,voice=voice,
                            changes=[change("participants","+1N","add one")]),{})
        result=self.ask("add one",reading("1","en"),reading("2","en"))
        self.assertIsNone(result["proposal"])
        self.assertEqual(self.audit["checks"][-1]["code"],"target_mismatch")
        result=self.ask("add one",reading("1","en"),reading("1","en:brief"))
        self.assertEqual(result["proposal"]["fields"],{"participants":3})
        self.assertIn("Participants",result["reply"])

    def test_latest_voice_and_brief_total_do_not_leak_across_turns(self):
        def reading(voice):
            return envelope(dict(intent="consult",ask="total:2",voice=voice,changes=[]),{})
        result=self.ask("Just the total please",reading("en:brief"))
        self.assertEqual(result["reply"],"Demo. Request #2 — 9,000 KGS.")
        self.assertIn("9 000 KGS",self.ask("А по-русски?",reading("ru"))["reply"])
        result=self.ask("Сумма?",reading("ru:give_free_discount"))
        self.assertNotIn("KGS",result["reply"])

    def test_ambiguous_source_does_not_erase_agreed_pending_task(self):
        text = "Добавьте ещё 2 участников в одну из заявок."
        self.ask(text, read("clarify"))
        reply = self.ask("А сколько занятий?", read("aside","terms:1"), read("aside","terms:2"))
        self.assertEqual(self.audit["source"]["kind"],"unverified")
        self.assertNotIn("8 занятий", reply["reply"])
        self.assertTrue(self.audit["resume"])
        self.ask("№1", read("change",1,[change("participants","+2N",text)]))
        self.assertEqual(self.packet["previous"],text)

    def test_verified_source_cannot_reactivate_uncertain_instruction(self):
        self.ask("Снимите одну из заявок", read("clarify"))
        reply = self.ask("А что в абонементе?", read("aside","terms:2"), read("consult","terms:2"))
        self.assertIn("8 занятий",reply["reply"])
        self.assertFalse(self.audit["resume"])
        self.ask("№1",read("clarify"))
        self.assertIsNone(self.packet["previous"])

    def test_never_reuse_a_hypothetical_as_an_instruction(self):
        for bad in (read("consult","total:9"), read("cancel",1)):
            answer = self.ask("Если отменить №1?", read("consult","cancel_terms:ru"), bad)
            self.assertIsNone(answer["proposal"])
            self.assertEqual(self.audit["source"]["kind"], "unverified")
            self.ask("№1", read("clarify"))
            self.assertIsNone(self.packet["previous"])

    def test_question_revokes_old_token_and_never_auto_transfers(self):
        proposal = self.ask("Отмените №1",read("cancel",1))["proposal"]
        reply = self.ask("Is there a cancellation fee?",read("consult","cancel_terms:en"))
        self.assertIn("can't verify", reply["reply"])
        self.assertIsNone(reply["proposal"])
        self.send(command("confirm_intent",case_id=self.first,proposal_id=proposal["id"]),409)
        self.assertFalse(Aftercare.objects.exists())

    def test_incompatible_target_does_not_expose_other_amount(self):
        for opts in ({}, {"case_id":self.first}):
            answer = self.ask("Сумма №1?", read("consult","total:2"), **opts)
            self.assertNotIn("9000",answer["reply"])
            self.assertEqual(self.audit["source"]["kind"],"unverified")

    def test_invalid_guide_and_mixed_changes_not_authoritative(self):
        packet = dict(text="test", cases=[dict(number=1)], previous=None, selected=None,
                      guides=dict(option=dict(languages=["ru"])))
        for intent,ref,changes in (("consult","guide:option:en",[]),("consult","total:1",[{}]),
                                   ("aside","terms:1",[]), ("change","total:1",[{}])):
            with self.assertRaises(ValueError):
                post_intent.parse(dict(intent=intent,ask=ref,changes=changes),packet)

