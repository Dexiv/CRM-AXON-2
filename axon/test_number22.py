"""Out-of-range replies never become sources of data for a different field."""
import os
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_dismiss22 as prev
from .core import openai_provider, questions
from .models import Audit, Offer, Operation
from .test_api import Lab, command
from .test_knowledge import Editor
from .test_prompt_flow import proposal


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class InvalidNumber(Editor, Lab, TestCase):
    install = prev.Dismissal.install
    case = prev.Dismissal.case
    packet = prev.Dismissal.packet
    period = prev.Dismissal.period

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL":"synthetic", "AXON_OPENAI_API_KEY":"mock"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def begin(self):
        self.period()
        self.transport.return_value = prev.DISMISS
        result = self.ask(prev.TEXT)
        self.assertEqual(self.case().focus["question"]["key"], "adults")
        self.transport.return_value = proposal(intent="clarify", ask="adults")
        return result["reply"]

    def test_feedback_uses_live_bounds_without_reusing_year_or_losing_answer_target(self):
        original = self.begin()
        event = command("message", text="2027")
        result = self.send(event)
        self.assertNotEqual(result["reply"], original)
        self.assertIn("от 1 до 12", result["reply"])
        self.assertNotIn("2027", result["reply"])
        self.assertEqual(self.case().fields, {"category": "Twin"})
        payload = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(payload["range_feedback"], payload["asked"])
        self.assertTrue(self.send(event)["duplicate"])
        self.transport.return_value = proposal(("adults","2","2"))
        self.ask("2")
        self.assertEqual(self.packet()["asked"], ["adults"])
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(self.case().fields, {"category":"Twin", "adults":2})
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_empty_suggestion_can_get_one_hint_but_not_a_loop(self):
        self.begin()
        self.transport.return_value = proposal(intent="clarify")
        self.assertIn("от 1 до 12", self.ask("0")["reply"])
        self.assertEqual(self.ask("15")["mode"], "waiting")

    def test_expired_prompt_cannot_create_feedback(self):
        self.begin()
        self.now.return_value += timedelta(seconds=900)
        self.assertNotIn("от 1 до 12", self.ask("13")["reply"])
        self.assertFalse(self.packet()["asked"])

    def test_sport_preserves_custom_question_target(self):
        self.open("sport")
        kind = ("kind","membership","Абонемент")
        self.transport.side_effect = [proposal(kind, ask="participants"), proposal(kind)]
        self.ask("Абонемент")
        self.assertEqual(self.case().focus["question"]["key"], "participants")
        self.transport.side_effect = None
        self.transport.return_value = proposal(intent="clarify", ask="participants")
        self.assertIn("от 1 до 8", self.ask("9")["reply"])
        self.assertEqual(self.case().fields, {"kind":"membership"})

    def test_boundary_is_data_driven_and_does_not_parse_normal_speech(self):
        spec = {"id":"x", "title":"Units", "type":"number", "min":0, "max":31}
        for text in ("0", "31", "2 шт", "32?", "5.5", "12/20", "2 0", "3\n2", "1" * 100):
            self.assertFalse(questions.range_feedback([spec], "x", text))
        for text in ("32", "  88  ", "２０２７"):
            self.assertIn("от 0 до 31", questions.range_feedback([spec], "x", text))
        self.assertFalse(questions.range_feedback([spec], "y", "32"))
        self.assertFalse(questions.range_feedback([dict(spec, type="text")], "x", "32"))
