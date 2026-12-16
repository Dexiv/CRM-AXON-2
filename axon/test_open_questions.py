"""3.2.1, 3.2.3–5. Quoted turns, corrections and withdrawals through the public API."""
from datetime import timedelta
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_prompt_flow as flow
from .core import openai_provider
from .models import Audit, Case, Message, Submission
from .test_api import BASE, Lab, command
from .test_knowledge import Editor, ENTRY
from .test_instructions import example


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class OpenQuestions(Editor, Lab, TestCase):
    install = flow.PromptRoute.install
    packet = flow.PromptRoute.packet

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "synthetic-only"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))
        self.install("apparel")

    def case(self):
        return Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])

    def first(self):
        self.transport.return_value = flow.proposal(("item", "Худи", "Худи"), ask="quantity")
        self.assertEqual(self.ask("Худи")["reply"], example("apparel")["assistant"]["questions"]["quantity"])
        return Message.objects.get(author="assistant").seq

    def divert(self):
        self.transport.return_value = flow.proposal(("color", "Синий", "Синий"), ask="size")
        self.assertEqual(self.ask("Синий")["reply"], example("apparel")["assistant"]["questions"]["size"])

    def test_explicit_reply_resumes_only_unfilled_field_with_no_prior_transcript(self):
        target = self.first()
        self.divert()
        item, = self.case().focus["open_questions"]
        self.assertEqual(set(item), {"key", "at", "event", "revision", "source"})
        self.assertEqual(item["key"], "quantity")
        self.publish_faq(url=BASE + "/profiles/apparel/knowledge")
        self.transport.return_value = flow.proposal(intent="clarify")
        self.assertEqual(self.ask("Где вход?")["reply"], ENTRY["answer"])
        self.transport.return_value = flow.proposal(intent="pause")
        self.ask("Подождите")
        self.transport.return_value = flow.proposal(("quantity", "2", "2"))
        event = command("message", text="2", reply_to_seq=target)
        result = self.send(event)
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(result["fields"], {"item": "Худи", "color": "Синий", "quantity": 2})
        self.assertEqual(result["missing"], ["size"])
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(Audit.objects.get(topic="case.command", payload__event=event["event_id"]
                                         ).payload["resumed_question"], item["event"])
        self.reject(target)

    def reject(self, target):
        before = self.case().fields
        self.transport.reset_mock()
        self.assertEqual(self.send(command("message", text="2", reply_to_seq=target), 409)["error"],
                         "stale_question")
        self.transport.assert_not_called()
        self.assertEqual(self.case().fields, before)

    def test_unquoted_reply_keeps_most_recent_focus(self):
        self.first()
        self.divert()
        self.transport.return_value = flow.proposal(("size", "M", "M"))
        self.assertEqual(self.ask("M")["missing"], ["quantity"])
        self.assertEqual(self.packet()["asked"], ["size"])

    def test_omitted_correction_competes_even_when_only_new_quantity_was_proposed(self):
        self.transport.return_value = flow.proposal(("item", "Худи", "Худи"), ("size", "M", "M"),
            ("color", "Синий", "Синий"), ("fulfillment", "Самовывоз", "Самовывоз"))
        first = self.ask("Худи M, Синий, Самовывоз")
        self.assertEqual(first["missing"], ["quantity"])
        self.transport.reset_mock()
        quantity = ("quantity", "2", "2 штуки")
        self.transport.side_effect = [flow.proposal(quantity), flow.proposal(quantity, ("size", "L", "L"))]
        result = self.ask("Не M, а L. 2 штуки")
        self.assertEqual(self.transport.call_count, 2)
        self.assertIn("size", {s["id"] for s in self.packet()["fields"]})
        self.assertEqual(self.case().fields, first["fields"])
        self.assertEqual(result["mode"], "waiting")
        self.assertTrue(Audit.objects.filter(payload__handoff_reason="verification_failed").exists())
        self.assertFalse(Submission.objects.exists())

    def test_restatement_with_an_addition_keeps_earlier_question(self):
        target = self.first()
        self.now.return_value += timedelta(seconds=899)
        self.transport.return_value = flow.proposal(("item", "Худи", "Худи"), ("color", "Синий", "синий"),
                                                    ask="size")
        self.assertEqual(self.ask("Худи, синий")["missing"], ["size", "quantity"])
        self.transport.return_value = flow.proposal(("quantity", "2", "2"))
        result = self.send(command("message", text="2", reply_to_seq=target))
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertEqual(result["fields"], {"item": "Худи", "color": "Синий", "quantity": 2})
        self.assertEqual(result["missing"], ["size"])

    def test_restatement_with_an_addition_does_not_renew_question_lifetime(self):
        target = self.first()
        original = self.case().focus["question"]
        self.now.return_value += timedelta(seconds=899)
        self.transport.return_value = flow.proposal(("item", "Худи", "Худи"), ("color", "Синий", "синий"),
                                                    ask="size")
        self.ask("Худи, синий")
        retained, = self.case().focus["open_questions"]
        self.assertEqual(retained["at"], original["at"])
        self.now.return_value += timedelta(seconds=1)
        self.reject(target)

    def test_real_replacement_with_an_addition_revokes_earlier_question(self):
        target = self.first()
        changes = (("item", "Футболка", "Футболка"), ("color", "Синий", "синий"))
        self.transport.side_effect = [flow.proposal(*changes, ask="size"), flow.proposal(changes[0])]
        result = self.ask("Футболка, синий")
        self.assertEqual(result["fields"], {"item": "Футболка", "color": "Синий"})
        self.assertNotIn("open_questions", self.case().focus)
        self.reject(target)

    def test_repeated_question_preserves_original_explicit_reply(self):
        target = self.first()
        self.transport.return_value = flow.proposal(("color", "Синий", "Синий"), ask="quantity")
        self.ask("Синий")
        self.now.return_value += timedelta(seconds=899)

        def later(*args):
            self.now.return_value += timedelta(seconds=2)
            return flow.proposal(("quantity", "2", "2"))

        self.transport.side_effect = later
        result = self.send(command("message", text="2", reply_to_seq=target))
        self.assertEqual(result["fields"]["quantity"], 2)
        self.assertEqual(self.packet()["asked"], ["quantity"])

    def test_intervening_fact_does_not_renew_earlier_deadline(self):
        target = self.first()
        self.now.return_value += timedelta(minutes=14)
        self.divert()
        self.now.return_value += timedelta(minutes=1)
        self.reject(target)

    def test_replacement_revokes_earlier_question(self):
        target = self.first()
        self.divert()
        self.transport.return_value = flow.proposal(("color", "Белый", "Белый"))
        self.assertEqual(self.ask("Белый")["fields"]["color"], "Белый")
        self.reject(target)

    def test_request_scope_review_neither_rewrites_nor_creates_a_case(self):
        self.first()
        self.divert()
        self.transport.reset_mock()
        self.transport.return_value = flow.proposal(intent="scope_review")
        event = command("message", text="А ещё для брата отдельно белую футболку M")
        self.assertEqual(self.send(event)["mode"], "waiting")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.case().fields, {"item": "Худи", "color": "Синий"})
        self.assertNotIn("open_questions", self.case().focus)
        trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(trace["handoff_reason"], "case_scope_review")
        self.transport.assert_called_once()
        self.assertFalse(Submission.objects.exists())

    def test_withdraw_and_add_in_same_turn_preserves_unrelated_facts(self):
        target = self.first()
        self.divert()
        self.transport.reset_mock()
        self.transport.return_value = flow.proposal(("color", None, "Уберите цвет"), ("size", "M", "M"))
        event = command("message", text="Уберите цвет, размер M")
        result = self.send(event)
        self.assertEqual(self.transport.call_count, 2)
        self.assertEqual(result["fields"], {"item": "Худи", "size": "M"})
        self.assertEqual(result["missing"], ["color", "quantity"])
        self.assertEqual(self.case().fields, result["fields"])
        trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(trace["withdrawn_fields"], ["color"])
        self.reject(target)
        self.assertFalse(Submission.objects.exists())

    def test_faq_cannot_label_an_unasked_number(self):
        self.publish_faq(url=BASE + "/profiles/apparel/knowledge")
        self.transport.return_value = flow.proposal(("quantity", "2", "2"))
        self.assertEqual(self.ask("Где вход? 2")["mode"], "waiting")
        self.assertFalse(self.case().fields)

    def test_bare_answer_after_pause_can_request_one_fresh_question_without_binding(self):
        self.first()
        self.now.return_value += timedelta(hours=3)
        self.transport.return_value = flow.proposal(intent="clarify")
        result = self.ask("2")
        self.assertEqual(self.packet()["asked"], [])
        self.assertEqual(result["reply"], example("apparel")["assistant"]["questions"]["quantity"])
        self.assertEqual(result["fields"], {"item": "Худи"})
        self.transport.return_value = flow.proposal(("quantity", "2", "2"))
        self.assertEqual(self.ask("2")["fields"]["quantity"], 2)
        self.assertEqual(self.packet()["asked"], ["quantity"])

