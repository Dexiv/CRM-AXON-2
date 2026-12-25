"""3.2.1–5. A delivered offer of help only permits a request to talk."""
from datetime import timedelta
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider, price_dialogue
from .models import Audit, Case, CaseEvent, Operation
from .test_api import Lab, command
from .test_changes34 import STAY
from .test_guard35 import read


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class DraftHelp(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="mock"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.original = self.issue(STAY)
        self.question = command("message", text="А завтрак включён?")
        self.model.return_value = read("price_inclusion_ru")
        self.assertEqual(self.send(self.question)["reply"], price_dialogue.REPLIES["inclusion"]["ru"])

    def ask(self, text, primary, second=None):
        self.model.reset_mock(side_effect=True)
        self.model.side_effect = [read(primary), read(second or primary)]
        event = command("message", text=text)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertFalse(Operation.objects.exists())
        self.wires = [json.loads(args.args[0]) for args in self.model.call_args_list]
        return result

    def offered(self, expected):
        self.assertTrue(self.wires)
        for body in self.wires:
            choices = body["text"]["format"]["schema"]["properties"]["intent"]["enum"]
            self.assertEqual("price_help_ru" in choices, expected)
            self.assertNotIn("завтрак", body["input"])
            self.assertNotIn(self.question["event_id"], body["input"])

    def test_verified_help_queues_once_and_links_the_unanswered_question(self):
        self.assertEqual(self.ask("Да, пожалуйста", "price_help_ru")["mode"], "waiting")
        self.offered(True)
        self.assertEqual(len(self.wires), 2)
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)
        self.assertEqual(Audit.objects.get(topic="case.command", payload__help_question_event=
                                           self.question["event_id"]).payload["mode"], "waiting")
        self.assertNotIn("draft_help", Case.objects.get().focus)

    def test_refusal_and_topic_change_cannot_be_replayed(self):
        self.assertEqual(self.ask("Нет, спасибо", "price_decline_ru")["mode"], "auto")
        self.offered(True)
        self.assertEqual(self.ask("А скидка будет?", "price_discount_ru")["mode"], "auto")
        self.offered(False)
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], self.original["id"])

    def test_mixed_votes_cannot_transfer(self):
        out = self.ask("Ну так…", "price_help_ru", "clarify")
        self.assertEqual(out["mode"], "auto")
        self.assertEqual(out["reply"], price_dialogue.REPLIES["unconfirmed"]["ru"])
        self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())

    def test_privacy_veto_not_an_acceptance(self):
        out = self.ask("А у соседа?", "price_help_ru", "privacy_ru")
        self.assertEqual(out["mode"], "auto")
        self.assertNotIn("draft_help", Case.objects.get().focus)

    def test_undelivered_invitation_cannot_be_offered(self):
        with patch("axon.workflow.Turn.question_delivered", return_value=False):
            self.assertEqual(self.ask("Спасибо", "acknowledge")["mode"], "auto")
        self.offered(False)

    def test_other_chat_does_not_inherit_offer(self):
        self.open()
        self.issue(STAY)
        self.assertEqual(self.ask("Спасибо", "acknowledge")["mode"], "auto")
        self.offered(False)

    def test_expiry_excludes_the_help_intent(self):
        self.now.return_value += timedelta(minutes=16)
        self.assertEqual(self.ask("Спасибо", "acknowledge")["mode"], "auto")
        self.offered(False)

    def test_explicit_staff_request_still_wins(self):
        self.assertEqual(self.ask("Позовите менеджера", "handoff")["mode"], "waiting")
        self.assertEqual(len(self.wires), 1)
