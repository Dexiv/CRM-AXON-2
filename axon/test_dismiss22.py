"""3.2.1, 3.2.3–5. No implicit deletion of saved facts or operation on dismiss."""
from datetime import timedelta
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_context21 as prior
from .core import openai_provider, reasoning
from .models import Audit, Offer, Operation, Submission
from .test_api import Lab, command
from .test_knowledge import Editor
from .test_model_transport import packet, answer, change
from .test_prompt_flow import proposal

DISMISS = proposal(prior.CATEGORY, intent="dismiss")
TEXT = "Twin, forget those dates"


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class Dismissal(Editor, Lab, TestCase):
    install = prior.Context21.install
    packet = prior.Context21.packet
    case = prior.Context21.case
    period = prior.Context21.period
    last_assistant = prior.Context21.last_assistant

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "mock"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def tearDown(self):
        for table in Offer, Operation, Submission:
            self.assertFalse(table.objects.exists())
        super().tearDown()

    def test_reset_and_choice_leave_no_year_source_or_old_reply_target(self):
        self.period()
        seq = self.last_assistant().seq
        self.transport.side_effect = [DISMISS, DISMISS]
        event = command("message", text=TEXT)
        result = self.send(event)
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(self.case().fields, {"category": "Twin"})
        self.assertNotIn(self.case().focus["question"]["key"], {"check_in", "check_out"})
        self.assertEqual(self.packet(-1)["clarification"], self.packet(-2)["clarification"])
        self.assertNotIn("changes", self.packet())
        self.assertNotIn("missing", self.packet())
        self.assertEqual(self.transport.call_count, 3)
        trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(trace["dismissed_clarification"], "check_in")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.send(command("message", text="2027", reply_to_seq=seq), 409)["error"],
                         "stale_question")
        self.assertEqual(self.transport.call_count, 3)
        self.transport.side_effect = None
        self.transport.return_value = proposal(*prior.DATES)
        self.ask("2027")
        for index in range(3, self.transport.call_count):
            self.assertNotIn("clarification", self.packet(index))
        self.assertEqual(self.case().fields, {"category": "Twin"})

    def test_pure_dismissal_does_not_repeat_the_question(self):
        self.period()
        old = self.last_assistant().body
        self.transport.return_value = proposal(intent="dismiss")
        result = self.ask("Про прежние даты забудьте.")
        self.assertEqual(result["mode"], "auto")
        self.assertNotEqual(old, result["reply"])
        self.assertNotIn("question", self.case().focus)
        self.assertEqual(self.case().fields, {})
        self.assertEqual(self.transport.call_count, 3)
        self.transport.return_value = proposal(intent="clarify", ask="check_in")
        self.ask("2027")
        self.assertFalse(self.packet()["asked"])
        self.assertNotIn("clarification", self.packet())

    def test_two_readings_must_agree_on_intent_even_for_same_choice(self):
        self.period()
        self.transport.side_effect = [DISMISS, proposal(prior.CATEGORY)]
        self.assertEqual(self.ask(TEXT)["mode"], "waiting")
        self.assertEqual(self.case().fields, {})

    def test_new_period_after_pure_withdrawal_uses_only_new_source(self):
        self.period()
        self.transport.return_value = proposal(intent="dismiss")
        self.ask("Про прежние даты забудьте.")
        self.transport.return_value = proposal(intent="clarify", ask="check_in")
        second = "С 15 по 17 марта"
        self.assertEqual(self.ask(second)["mode"], "auto")
        self.transport.return_value = proposal(("check_in","2027-03-15","2027"),
                                               ("check_out","2027-03-17","2027"))
        self.ask("2027")
        self.assertEqual(self.packet()["clarification"]["text"], second)
        self.assertEqual(self.case().fields["check_out"], "2027-03-17")

    def test_intake_can_start_a_new_clarification_after_dismissal_and_replay(self):
        self.install("apparel")
        self.transport.return_value = proposal(intent="clarify", ask="item")
        self.assertEqual(self.ask("Пока выбираю")["mode"], "auto")
        self.transport.return_value = proposal(intent="dismiss")
        self.assertEqual(self.ask("Забудьте предыдущий выбор")["mode"], "auto")
        self.transport.return_value = proposal(intent="clarify", ask="item")
        self.assertEqual(self.ask("Уточните варианты")["mode"], "auto")
        self.assertNotIn("clarification", self.packet())

    def test_even_identical_readings_cannot_hide_competing_or_overquoted_choice(self):
        data = packet(asked=["size"], clarification={"asked":"size", "text":"M or L?"})
        for text, evidence in (("Розы или Тюльпаны, размер снимаю", "Розы"),
                               ("Розы, отмените заказ, пожалуйста", "Розы, отмените заказ")):
            with self.assertRaisesRegex(ValueError, "option_conflict"):
                reasoning.checked(dict(data, text=text),
                                  answer("dismiss",[change("kind","Розы",evidence)]), 1)

    def test_verifier_cannot_add_a_dismissal(self):
        self.period()
        self.transport.side_effect = [proposal(prior.CATEGORY), DISMISS]
        self.assertEqual(self.ask(TEXT)["mode"], "waiting")
        self.assertEqual(self.case().fields, {})

    def test_expired_question_cannot_authorize_a_dismissal(self):
        self.period()
        self.now.return_value += timedelta(seconds=900)
        self.transport.return_value = DISMISS
        self.assertEqual(self.ask(TEXT)["mode"], "waiting")
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(self.case().fields, {})

    def test_double_reading_preserves_original_fact_on_timeout(self):
        self.transport.return_value = proposal(("adults", "2", "двое взрослых"))
        self.ask("двое взрослых")
        self.period()
        self.transport.side_effect = [DISMISS, TimeoutError("synthetic")]
        event = command("message", text=TEXT)
        self.assertEqual(self.send(event)["mode"], "waiting")
        audit = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(self.case().fields, {"adults": 2})
        self.assertNotIn("dismissed_clarification", audit)
        self.assertEqual(audit["interpretation"]["usage"]["checks"][-1]["code"], "timeout")
        self.assertEqual(audit["interpretation"]["usage"]["checks"][-1]["phase"], "verification")
        before = self.transport.call_count
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(before, self.transport.call_count)

    def test_apparel_independent_choice_is_saved_while_quantity_stays_unknown(self):
        self.install("apparel")
        self.transport.return_value = proposal(prior.earlier.ITEM, prior.earlier.SIZE, prior.earlier.COLOR,
                                              ask="quantity")
        self.ask("Худи M Синий, может два или три")
        self.transport.return_value = proposal(prior.earlier.PICKUP, intent="dismiss")
        result = self.ask("Количество пока снимаю, Самовывоз")
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(result["missing"], ["quantity"])
        self.assertEqual(self.case().fields["fulfillment"], "Самовывоз")
        self.assertNotIn("question", self.case().focus)
        self.assertNotIn("?", result["reply"])

    def test_sport_participants_survive_while_service_stays_unknown(self):
        self.open("sport")
        self.transport.side_effect = [proposal(intent="clarify", ask="service")]
        self.ask("Йога или бассейн?")
        upd = proposal(("participants", "2", "эки киши"), intent="dismiss")
        self.transport.side_effect = [upd, upd]
        result = self.ask("Аларды карабайбыз, эки киши")
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(self.case().fields, {"participants": 2})
        self.assertIn("service", result["missing"])

    def test_missing_evidence_or_replacing_existing_fact_is_rejected(self):
        data = packet(asked=["color"], clarification={"asked":"color", "text":"Black or white?"})
        for text, value, facts in [("M", "M", {}), ("M 27", "M", {}),
                                   ("M, clear prior?", "M", {}), ("M, clear prior", "M", {"size":"L"})]:
            with self.assertRaises(ValueError):
                reasoning.checked(dict(data, text=text, facts=facts), answer("dismiss",
                    [change("size",value,"M")]), 1)

    def test_active_calendar_value_excludes_dismiss_from_wire_schema(self):
        self.period()
        data = self.packet()
        data.update(asked=["check_in"], clarification={"text": prior.PERIOD, "asked":"check_in"},
                    facts={"check_out": "2027-02-12"})
        from .core import model_transport
        body, _ = model_transport._request(data, "synthetic")
        self.assertNotIn("dismiss", json.loads(body)["text"]["format"]["schema"]["properties"]["intent"]["enum"])

