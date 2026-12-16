"""0.18. Exercise the grader with incorrect readings, broken links and missed delays."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
import os
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from tools import dialogue_suite, model_pilot as pilot, pilot_expectations
from . import test_prompt_flow as flow
from .core import openai_provider
from .test_api import Lab


class DialogueSuite(SimpleTestCase):
    def test_coverage_and_immutable_inputs(self):
        cases, meta = pilot.read_suite("dialogue")
        self.assertEqual((len(cases), sum(len(c["turns"]) for c in cases)), (18, 67))
        self.assertEqual({c["profile"] for c in cases}, pilot.APPROVED_PROFILES.keys())
        self.assertTrue(dialogue_suite.unchanged(meta["dialogue_banks"]))
        self.assertFalse(dialogue_suite.unchanged({**meta["dialogue_banks"], "hotel": "edited"}))
        self.assertEqual(pilot.read_suite("dialogue", smoke=True)[0], cases[:1])
        with patch.object(dialogue_suite, "path") as path:
            path.return_value.read_bytes.return_value = b'{"version": 1}'
            with self.assertRaisesRegex(ValueError, "bank changed"):
                pilot.read_suite("dialogue")

    def test_every_answer_has_an_oracle_without_the_model_script(self):
        cases, _ = pilot.read_suite("dialogue")
        for case in cases:
            for step in case["turns"]:
                step.pop("script")
                for key in step["ask"] or [None]:
                    reply = pilot_expectations.expected_reply(step, key)
                    self.assertEqual(bool(reply), step["mode"] == "auto")

    def test_bad_reference_or_ungraded_mode_rejected_before_inference(self):
        cases, _ = pilot.read_suite("dialogue")
        for bad in ({"reply_to_turn": 1}, {"reply_to_turn": True}, {"after_seconds": -1},
                    {"ask": ["private"]}, {"ask": [], "mode": "waiting"},
                    {"ask": ["check_in"], "reaction": "pause"}):
            case = deepcopy(cases[0])
            for t in case["turns"]:
                if t.get("reaction") is None:
                    t.pop("reaction")
            case["turns"][0].update(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dialogue_suite.bind(case)

    def test_pause_is_verified_on_django_clock(self):
        clock = pilot.DialogueClock()
        with patch("django.utils.timezone.now", return_value=pilot.START):
            with self.assertRaisesRegex(RuntimeError, "clock"):
                clock.advance(90)
        installed = pilot.DialogueClock()
        with patch("django.utils.timezone.now", new=installed):
            installed.advance(121)
            self.assertGreaterEqual(installed(), pilot.START + timedelta(seconds=121))
        self.assertEqual(pilot.DialogueClock().offset, 0)

    def test_reply_context_requires_exact_audited_event_even_for_repeated_field(self):
        replies = {1: (2, "first"), 2: (4, "next")}
        target = {"reply_to_turn": 1}
        valid = {"reply_to_seq": 2, "resumed_question": "first"}
        for audit in ({}, {"reply_to_seq": 2}, dict(valid, reply_to_seq=4),
                      dict(valid, resumed_question="next")):
            self.assertEqual(pilot.reply_errors(target, replies, audit), ["reply_context"])
        self.assertEqual(pilot.reply_errors(target, replies, valid), [])
        self.assertEqual(pilot.reply_errors({"reply_to_turn": 2}, replies, {"reply_to_seq": 4}), [])


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class NegativeControls(Lab, TestCase):
    install = flow.PromptRoute.install

    def setUp(self):
        super().setUp()
        self.install("apparel")
        self.org.slug = "nomad-lab"
        self.org.save(update_fields=["slug"])
        self.cases = {c["id"]: c for c in pilot.read_suite("dialogue")[0]}
        self.meter = pilot.Meter("openai", None, live=False, max_calls=35, budget=Decimal("0.25"))
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
            AXON_OPENAI_MODEL=self.meter.model, AXON_OPENAI_API_KEY="synthetic-only"))
        self.enterContext(patch.object(openai_provider, "_post", new=self.meter.request))

    def run_case(self, case):
        clock = pilot.DialogueClock()
        with patch("django.utils.timezone.now", new=clock):
            return pilot.dialogue(case, self.admin, self.meter, 1, clock=clock)

    def test_simulated_repetition_instead_of_pause_is_detected_even_if_later_corrected(self):
        case = self.cases["apparel_18_retraction"]
        case["turns"][2]["script"] = {"intent": "clarify", "changes": [], "ask": "color"}
        result = self.run_case(case)
        self.assertFalse(result["passed"])
        step = result["turns"][2]
        self.assertIn("extra_question", step["errors"])
        self.assertIn("reaction", step["errors"])
        self.assertEqual(step["diagnostics"]["extra_question"], 1)
        self.assertEqual(result["turns"][-1]["errors"], [])

    def test_expired_quoted_response_is_a_failed_case_without_new_call(self):
        case = self.cases["apparel_18_restate"]
        case["turns"][-1]["after_seconds"] = 901
        result = self.run_case(case)
        self.assertFalse(result["passed"])
        self.assertEqual(result["turns"][-1]["errors"], ["reply_context"])
        self.assertEqual(result["turns"][-1]["calls"], [])
        summary = pilot.summarize([result], self.meter, [case], 1)
        coverage = summary["dialogue_metrics"]["overall"]["coverage"]
        self.assertEqual((coverage["observed_turns"], coverage["diagnosed_turns"]), (4, 3))

