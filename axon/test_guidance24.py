"""3.2.1, 3.2.3–5. Scope, priorities, freshness and actual delivered reply targets."""
from datetime import timedelta
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .core.questions import after_progress
from .models import Audit, Offer, Operation
from .test_api import HOTEL, STAY, Lab, command
from .test_defer20 import DeferredQuestions
from .test_knowledge import Editor
from .test_prompt_flow import proposal


class Ranking(TestCase):
    def test_only_safe_public_candidates_from_the_active_step(self):
        fields = [dict(id=k, type=t) for k, t in zip("abcdef", (
            "number", "number", "text", "choice", "date", "date"))]

        def rank(default, needs, history):
            return after_progress(default, list(needs), list(history), fields, set(), {"c": {}})

        self.assertEqual(rank("a", "abc", "a"), ("a", "no_safe_alternative"))
        self.assertEqual(rank("b", "abc", "a"), ("a", "keep_binding"))
        self.assertEqual(rank("f", "ef", "e"), ("e", "keep_binding"))
        self.assertEqual(rank("a", "abcd", "a"), ("d", "alternative"))
        self.assertEqual(rank("e", "efd", "e"), ("d", "alternative"))
        self.assertEqual(rank("e", "ef", "e"), ("e", "no_safe_alternative"))
        self.assertEqual(rank("d", "dae", "ad"), ("e", "alternative"))
        self.assertEqual(rank("d", "dae", "a"), ("d", "fresh"))
        self.assertEqual(after_progress("a", ["a","d"], ["a"], fields, {"d"}, {})[0], "a")


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class GuidedQuestions(Editor, Lab, TestCase):
    case = DeferredQuestions.case
    packet = DeferredQuestions.packet
    last_assistant = DeferredQuestions.last_assistant
    install = DeferredQuestions.install

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
            AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="synthetic-only"))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def send_reading(self, text, *changes, intent="update", ask=""):
        self.transport.side_effect = None
        self.transport.return_value = proposal(*changes, ask=ask, intent=intent)
        if ask:
            self.transport.side_effect = [self.transport.return_value, proposal(*changes)]
        event = command("message", text=text)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        audit = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        return result, audit

    def test_corrected_value_does_not_repeat_or_grant_earlier_reply_authority(self):
        _, first = self.send_reading("2 rooms", ("rooms", "2", "2 rooms"))
        old = self.last_assistant().seq
        self.assertEqual(first["asked"], "check_in")
        result, second = self.send_reading("3 rooms", ("rooms", "3", "3 rooms"), ask="check_in")
        self.assertEqual(second["asked"], "adults")
        self.assertEqual(second["question_selection"], {"default":"check_in", "reason":"alternative"})
        self.assertIn("check_in", result["missing"])
        self.assertEqual(self.case().focus["question"]["recent"][0][0], "check_in")
        self.transport.reset_mock()
        self.send(command("message", text="2", reply_to_seq=old), 409)
        self.transport.assert_not_called()
        self.send_reading("2", ("adults", "2", "2"))
        self.assertEqual(self.packet()["asked"], ["adults"])
        self.assertNotIn("recent", self.packet())
        self.assertEqual(self.case().fields, {"rooms": 3, "adults": 2})
        self.assertFalse(Offer.objects.exists())

    def test_sport_prefers_unasked_choice_after_correction(self):
        self.open("sport")
        _, first = self.send_reading("yoga", ("service", "yoga", "yoga"))
        self.assertIn(first["asked"], ("kind", "participants"))
        # A second eligible question in the same step exists after a change.
        _, second = self.send_reading("swimming", ("service", "swimming", "swimming"))
        self.assertIn(second["asked"], ("kind", "participants"))
        self.assertNotEqual(first["asked"], second["asked"])
        self.assertEqual(self.case().fields, {"service":"swimming"})
        self.assertFalse(Operation.objects.exists())

    def test_expired_prompt_cannot_suppress_new_question(self):
        self.send_reading("2 rooms", ("rooms", "2", "2 rooms"))
        self.now.return_value += timedelta(seconds=900)
        _, later = self.send_reading("3 rooms", ("rooms", "3", "3 rooms"))
        self.assertEqual(later["asked"], "check_in")
        self.assertNotIn("question_selection", later)
        self.assertNotIn("recent", self.case().focus["question"])

    def dates(self):
        _, trace = self.send_reading("2027-02-14 / 2027-02-16",
            ("check_in","2027-02-14","2027-02-14"), ("check_out","2027-02-16","2027-02-16"))
        self.assertEqual(trace["asked"], "adults")
        return self.case().focus["question"]

    def test_verified_aside_keeps_numeric_question_for_one_turn_without_renewal(self):
        original = self.dates()
        self.now.return_value += timedelta(seconds=40)
        result, trace = self.send_reading("Additionally, Twin", ("category","Twin","Twin"), intent="supplement")
        self.assertTrue(trace["kept_after_supplement"])
        self.assertEqual(trace["deferred_question"], "adults")
        self.assertNotIn("asked", trace)
        self.assertCountEqual(result["missing"], ["adults","rooms","children_ages"])
        kept = self.case().focus["question"]
        self.assertEqual((kept["at"], kept["event"]), (original["at"], original["event"]))
        self.send_reading("2", ("adults", "2", "2"))
        self.assertEqual(self.packet()["asked"], ["adults"])
        self.assertEqual(self.case().fields["adults"], 2)
        self.assertNotIn("rooms", self.case().fields)

    def test_second_aside_cannot_perpetually_defer_the_question(self):
        self.dates()
        self.send_reading("Additionally, Twin", ("category","Twin","Twin"), intent="supplement")
        _, trace = self.send_reading("And also 2 rooms", ("rooms","2","2 rooms"), intent="supplement")
        self.assertEqual(trace["asked"], "adults")
        self.assertNotIn("deferred_question", trace)

    def test_ordinary_update_never_silently_defers_competing_numeric_fields(self):
        self.dates()
        _, trace = self.send_reading("Twin", ("category","Twin","Twin"))
        self.assertEqual(trace["asked"], "adults")
        self.assertNotIn("kept_after_supplement", trace)

    def hidden_option(self):
        config = self.admin.get(HOTEL).json()["config"]
        config["profile"]["fields"].append(dict(id="custom_slot", type="text", max_length=48,
            title="Extra", required=["search","quote"]))
        self.configure(config)
        self.open()

    def test_hidden_candidate_never_replaces_an_eligible_question(self):
        self.hidden_option()
        self.dates()
        result, trace = self.send_reading("Twin", ("category","Twin","Twin"))
        self.assertIn("custom_slot", result["missing"])
        self.assertEqual(trace["asked"], "adults")
        self.assertNotIn("custom_slot", str(self.packet()))
        self.assertNotIn("Extra", result["reply"])

    def test_historical_hidden_focus_cannot_export_the_reply(self):
        self.hidden_option()
        self.dates()
        case = self.case()
        case.focus["question"]["key"] = "custom_slot"
        case.save(update_fields=["focus"])
        self.transport.reset_mock()
        self.assertEqual(self.ask("synthetic value")["mode"], "waiting")
        self.transport.assert_not_called()

    def test_only_private_requirement_routes_to_form_before_any_call(self):
        self.hidden_option()
        result = self.send(command("quote", fields=STAY))
        self.assertIn("форм", result["reply"])
        self.assertNotIn("question", self.case().focus)
        self.assertEqual(self.ask("synthetic")["mode"], "waiting")
        self.transport.assert_not_called()

    def test_quoted_prompt_survives_hold_without_duplicating_active_prompt(self):
        self.send_reading("2027-02-14 / 2027-02-16",
            ("check_in","2027-02-14","2027-02-14"), ("check_out","2027-02-16","2027-02-16"), ask="rooms")
        old = self.last_assistant().seq
        _, second = self.send_reading("Twin", ("category","Twin","Twin"))
        self.assertEqual(second["asked"], "adults")
        before, = self.case().focus["open_questions"]
        self.now.return_value += timedelta(seconds=30)
        _, third = self.send_reading("Also no children", ("children_ages","none","no children"),
                                     intent="supplement")
        self.assertTrue(third["kept_after_supplement"])
        after, = self.case().focus["open_questions"]
        self.assertEqual((after["key"], after["at"], after["event"]), ("rooms", before["at"], before["event"]))
        self.transport.return_value = proposal(("rooms","2","2"))
        self.send(command("message", text="2", reply_to_seq=old))
        self.assertEqual(self.packet()["asked"], ["rooms"])
        self.assertEqual(self.case().fields["rooms"], 2)
        self.assertNotIn("adults", self.case().fields)
