"""3.2.1, 3.2.3–5. End-to-end checks with only the provider boundary replaced."""
from datetime import timedelta
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_defer20 as earlier
from .core import openai_provider, reasoning
from .models import Offer, Operation, Submission
from .test_api import Lab
from .test_knowledge import Editor
from .test_prompt_flow import proposal


PERIOD = "С 10 по 12 февраля"
CATEGORY = ("category", "Twin", "Twin")
DATES = (("check_in", "2027-02-10", "2027"), ("check_out", "2027-02-12", "2027"))


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class Context21(Editor, Lab, TestCase):
    install = earlier.DeferredQuestions.install
    packet = earlier.DeferredQuestions.packet
    case = earlier.DeferredQuestions.case
    last_assistant = earlier.DeferredQuestions.last_assistant
    start = earlier.DeferredQuestions.start

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "synthetic-only"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def period(self):
        self.transport.return_value = proposal(intent="clarify", ask="check_in")
        self.ask(PERIOD)
        item = self.case().focus["question"]
        self.assertTrue(item["explicit_period"])
        return item

    def year(self):
        self.transport.side_effect = [proposal(*DATES), proposal(*DATES)]
        self.ask("2027")
        for index in (-1, -2):
            self.assertEqual(self.packet(index)["clarification"], {"asked": "check_in", "text": PERIOD})
        self.assertEqual(self.case().fields["check_out"], "2027-02-12")
        self.assertFalse(Operation.objects.exists())

    def test_calendar_beats_competing_suggestion_without_custom_order(self):
        original = self.period()
        self.transport.side_effect = [proposal(CATEGORY, ask="adults"), proposal(CATEGORY)]
        self.ask("Twin")
        self.assertEqual(self.case().focus["question"]["source_event"], original["event"])
        self.year()

    def test_polite_addition_keeps_calendar_source_without_renewal(self):
        original = self.period()
        self.now.return_value += timedelta(seconds=42)
        update = proposal(("children_ages", "none", "без детей"), intent="supplement")
        self.transport.side_effect = [update, update]
        self.ask("И ещё, без детей, спасибо")
        current = self.case().focus["question"]
        self.assertEqual(current["source_at"], original["at"])
        self.assertEqual(current["source_event"], original["event"])
        self.year()

    def test_expired_source_does_not_survive_a_recent_followup(self):
        self.period()
        self.now.return_value += timedelta(seconds=899)
        update = proposal(CATEGORY, intent="supplement")
        self.transport.side_effect = [update, update]
        self.ask("И ещё Twin")
        self.now.return_value += timedelta(seconds=1)
        self.transport.side_effect = None
        self.transport.return_value = proposal(intent="clarify", ask="check_in")
        self.ask("2027")
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(self.case().fields, {"category": "Twin"})

    def test_one_reading_cannot_carry_a_cancelled_period(self):
        self.period()
        self.transport.side_effect = [proposal(CATEGORY, intent="supplement"), proposal(CATEGORY)]
        self.ask("Twin, а про те даты забудьте")
        self.assertNotIn("source_event", self.case().focus["question"])
        self.assertEqual(self.case().fields, {"category": "Twin"})

    def test_wide_first_excerpt_cannot_hide_cancellation_from_verifier(self):
        self.period()
        text = "Twin, а про те даты забудьте"
        wide = proposal(("category", "Twin", text), intent="supplement")
        self.transport.side_effect = [wide, proposal(CATEGORY)]
        self.ask(text)
        self.assertNotIn("source_event", self.case().focus["question"])
        self.assertEqual(self.case().fields, {"category": "Twin"})

    def test_even_matching_excerpts_cannot_hide_new_days_inside_a_choice(self):
        self.period()
        text = "Twin 12-14 June"
        broad = proposal(("category", "Twin", text), intent="supplement")
        self.transport.side_effect = [broad, broad]
        self.ask(text)
        self.assertNotIn("source_event", self.case().focus["question"])
        self.assertFalse(Offer.objects.exists())

    def test_matching_wide_excerpts_do_not_reauthorize_a_cancelled_period(self):
        self.period()
        text = "Twin, forget those dates"
        wide = proposal(("category", "Twin", text), intent="supplement")
        self.transport.side_effect = [wide, wide]
        self.ask(text)
        self.assertNotIn("source_event", self.case().focus["question"])
        self.assertEqual(self.case().fields, {"category": "Twin"})
        self.transport.side_effect = None
        self.transport.return_value = proposal(*DATES)
        self.ask("2027")
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(self.case().fields, {"category": "Twin"})
        self.assertFalse(Offer.objects.exists())

    def test_choice_boundaries_are_language_and_profile_independent(self):
        from .core.evidence import broad_choice
        from .core.proposal import Proposal
        spec = [{"type": "choice", "id": "field_x"}]
        for label, text, blocked in [
                ("Sky+", "«Sky+»", False), ("Тоо", "ТОО, башка", True),
                ("A", "A", False), ("A", "BETA", False), ("Nº 5", "Ｎº 5, stop", True),
                ("A", "A A", True), ("青", "青。", False)]:
            proposed = Proposal("update", {"field_x": label}, "model_fields", 1,
                                spans={"field_x": (0, len(text))})
            self.assertEqual(broad_choice(text, spec, proposed), blocked, text)

    def test_repaired_verification_retains_context_only_after_agreement(self):
        self.period()
        update = proposal(CATEGORY, intent="supplement")
        invalid = proposal(("category", "Twin", "twin"), intent="supplement")
        self.transport.side_effect = [update, invalid, update]
        self.ask("Please, Twin")
        self.assertIn("source_event", self.case().focus["question"])
        self.year()

    def test_intake_blind_agreement_saves_one_question_then_binds_number(self):
        self.start()
        update = proposal(earlier.PICKUP, intent="supplement")
        self.transport.side_effect = [update, update]
        result = self.ask("А, и ещё Самовывоз, пожалуйста")
        self.assertEqual(result["reply"], earlier.RECEIPT)
        self.assertEqual(self.transport.call_count, 3)
        self.assertEqual(self.packet(-1)["fields"], self.packet(-2)["fields"])
        self.assertNotIn("missing", self.packet())
        self.assertNotIn("changes", self.packet())
        self.transport.side_effect = None
        self.transport.return_value = proposal(("quantity", "2", "2"))
        self.assertEqual(self.ask("2")["fields"]["quantity"], 2)
        self.assertFalse(Submission.objects.exists())

    def test_intake_disagreement_keeps_fact_but_does_not_hide_prompt(self):
        self.start()
        self.transport.side_effect = [proposal(earlier.PICKUP, intent="supplement"), proposal(earlier.PICKUP)]
        result = self.ask("Самовывоз, а количество пока не знаю")
        self.assertNotEqual(result["reply"], earlier.RECEIPT)
        self.assertEqual(self.case().fields["fulfillment"], "Самовывоз")
        self.assertNotIn("deferred", self.case().focus["question"])

    def test_sport_addition_then_single_word(self):
        self.open("sport")
        self.transport.return_value = proposal(("kind", "membership", "Абонемент"))
        self.ask("Абонемент")
        update = proposal(("participants", "2", "эки киши"), intent="supplement")
        self.transport.side_effect = [update, update]
        self.assertEqual(self.ask("Анан дагы, эки киши, please")["reply"], earlier.RECEIPT)
        self.assertFalse(Offer.objects.exists())
        self.transport.side_effect = None
        self.transport.return_value = proposal(("service", "yoga", "Yoga"))
        self.assertEqual(self.ask("Yoga")["offer"]["total"], "6000.00")
        self.assertFalse(Operation.objects.exists())

    def test_extra_digits_and_question_punctuation_block_extended_receipt(self):
        self.start()
        self.transport.return_value = proposal(earlier.PICKUP, intent="supplement")
        result = self.ask("Самовывоз, 2 или 3？")
        self.assertNotEqual(result["reply"], earlier.RECEIPT)
        self.assertEqual(self.transport.call_count, 2)
        schema = json.loads(self.transport.call_args_list[0].args[0])["text"]["format"]["schema"]
        self.assertNotIn("supplement", schema["properties"]["intent"]["enum"])

    def test_scope_and_replacement_cannot_authorize_supplement(self):
        from .core.proposal import Proposal
        for message, facts, asked in [("M 3", {}, ["b"]), ("M чем", {"a": "L"}, ["b"]),
                                      ("M чем", {}, ["a"]), ("M что?", {}, ["b"])]:
            data = dict(text=message, facts=facts, asked=asked)
            change = Proposal("update", {"a": "M"}, "model_fields", 1, {"a": (0, 1)})
            self.assertFalse(reasoning.supplement_candidate(data, change))

