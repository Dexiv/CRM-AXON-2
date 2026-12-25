"""3.1.2, 3.2.1, 3.2.3–5. Preserve one delivered question across an unrelated correction."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_defer20 as deferred
from .core import openai_provider
from .models import Audit, Offer, Operation
from .test_api import HOTEL, Lab, command
from .test_collection_stages import DATES, PARTY, ROOMS
from .test_prompt_flow import proposal


TWO = ("adults", "2", "два взрослых")
THREE = ("adults", "3", "трое взрослых")
NONE = ("children_ages", "none", "без детей")


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class CorrectionFocus(Lab, TestCase):
    case = deferred.DeferredQuestions.case
    last_assistant = deferred.DeferredQuestions.last_assistant
    packet = deferred.DeferredQuestions.packet

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="synthetic"))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def hotel(self, **settings):
        config = self.admin.get(HOTEL).json()["config"]
        config["assistant"].update(settings)
        self.configure(config)
        self.open()

    def turn(self, text, *changes, ask="", verify=None, intent="update", mode="auto", proof=None):
        self.transport.reset_mock()
        first = proposal(*changes, ask=ask, intent=intent)
        second = verify or (first if intent == "consult" else proposal(*changes))
        self.transport.side_effect = [first, second] + ([proof] if proof else [])
        event = command("message", text=text)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(result["mode"], mode, self.trace)
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())
        return result

    def waiting_for_rooms(self):
        self.turn(TWO[2], TWO)
        self.assertEqual(self.trace["asked"], "check_in")
        self.turn(NONE[2], NONE)
        self.assertEqual(self.trace["asked"], "rooms")
        return self.case().focus["question"]

    def kept(self, result, before, calls=2):
        self.assertEqual(self.transport.call_count, calls)
        self.assertNotIn("?", result["reply"])
        self.assertNotIn("asked", self.trace)
        self.assertTrue(self.trace["kept_after_correction"])
        self.assertEqual(self.trace["deferred_question"], before["key"])
        self.assertEqual(self.trace["deferred_event"], before["event"])
        case = self.case()
        current = case.focus["question"]
        self.assertTrue(current["deferred"])
        self.assertEqual(current["revision"], case.revision)
        for key in ("source", "at", "event", "key"):
            self.assertEqual(current[key], before[key])

    def asked(self, key):
        self.assertNotIn("kept_after_correction", self.trace)
        self.assertNotIn("deferred_question", self.trace)
        self.assertEqual(self.trace["asked"], key)
        self.assertEqual(self.case().focus["question"]["key"], key)

    def test_guide_then_one_correction_preserves_actual_question_for_short_answer(self):
        self.hotel(guides={"children_ages": dict(scope="Возраст детей", answers={"ky": "Толук жашын жазыңыз."})})
        self.turn("Салам, эки чоң киши барабыз.", ("adults", "2", "эки чоң киши барабыз"))
        self.asked("check_in")
        self.turn("Эгер балдарды да ала барсак, баасын эсептеш үчүн эмнени айтышыбыз керек?",
                  intent="consult", ask="children_ages@ky")
        self.assertNotIn("asked", self.trace)
        self.turn("Балдар барбайт экен.", ("children_ages", "none", "Балдар барбайт экен"))
        self.asked("rooms")
        original = self.case().focus["question"]
        self.now.return_value += timedelta(seconds=45)
        text = "Жаңылыпмын, чоңдор үчөө болот."
        proof = proposal(("magnitude", 3, "үчөө"), intent="number")
        result = self.turn(text, ("adults", "3", text), proof=proof)
        self.kept(result, original, calls=3)
        self.assertCountEqual(result["missing"], ["rooms", "check_in", "check_out"])
        self.assertEqual(self.case().fields, {"adults": 3, "children_ages": "none"})
        self.turn("2", ("rooms", "2", "2"))
        self.assertEqual(self.packet(0)["asked"], ["rooms"])
        self.assertEqual(self.case().fields, {"adults": 3, "children_ages": "none", "rooms": 2})
        self.asked("check_in")

    def test_receipt_cannot_be_quoted_and_original_expires_at_900_seconds(self):
        original = self.waiting_for_rooms()
        seq = self.last_assistant().seq
        self.now.return_value += timedelta(seconds=899)
        self.kept(self.turn(THREE[2], THREE), original)
        self.transport.reset_mock()
        self.send(command("message", text="2", reply_to_seq=self.last_assistant().seq), 409)
        self.now.return_value += timedelta(seconds=1)
        self.send(command("message", text="2", reply_to_seq=seq), 409)
        self.transport.assert_not_called()
        self.assertNotIn("rooms", self.case().fields)

    def test_second_correction_must_deliver_a_fresh_question(self):
        original = self.waiting_for_rooms()
        self.kept(self.turn(THREE[2], THREE), original)
        self.turn(TWO[2], TWO)
        self.asked("check_in")
        self.assertNotEqual(self.case().focus["question"]["event"], original["event"])

    def test_independent_addition_is_not_a_correction(self):
        self.waiting_for_rooms()
        self.turn("Twin", ("category", "Twin", "Twin"))
        self.asked("check_in")
        self.assertEqual(self.case().fields["category"], "Twin")

    def test_correcting_and_adding_in_one_turn_cannot_carry_reply_authority(self):
        self.waiting_for_rooms()
        self.turn("трое взрослых, Twin", THREE, ("category", "Twin", "Twin"))
        self.asked("check_in")
        self.assertEqual(self.case().fields, {"adults": 3, "children_ages": "none", "category": "Twin"})

    def test_mixed_question_cannot_be_silenced_by_full_quote(self):
        self.waiting_for_rooms()
        text = "трое взрослых. Можно с собакой?"
        self.turn(text, ("adults", "3", text))
        self.asked("check_in")

    def test_incomplete_verifier_quote_cannot_authorize_a_hold(self):
        self.waiting_for_rooms()
        text = "Поправка, трое взрослых"
        self.turn(text, ("adults", "3", text), verify=proposal(THREE))
        self.asked("check_in")
        self.assertEqual(self.case().fields["adults"], 3)

    def test_disagreement_on_replacement_does_not_change_the_booking(self):
        self.waiting_for_rooms()
        before = self.case().fields
        self.turn(THREE[2], THREE, verify=proposal(("adults", "4", THREE[2])), mode="waiting")
        self.assertEqual(self.case().fields, before)
        self.assertNotIn("deferred_question", self.trace)

    def test_business_priority_survives_correction_and_model_suggestion(self):
        self.hotel(question_order=["rooms"])
        self.turn("два взрослых, без детей", TWO, NONE)
        self.asked("rooms")
        self.turn(THREE[2], THREE)
        self.asked("rooms")
        self.turn(TWO[2], TWO, ask="check_in")
        self.asked("rooms")

    def test_explicit_request_for_clarification_blocks_a_hold(self):
        self.waiting_for_rooms()
        self.turn(THREE[2], THREE, ask="check_in")
        self.asked("check_in")

    def test_holding_a_question_does_not_advance_the_collection_group(self):
        self.hotel(collection_steps=[ROOMS, DATES, PARTY])
        self.turn(TWO[2], TWO)
        self.asked("rooms")
        before = self.case().focus["question"]
        self.kept(self.turn(THREE[2], THREE), before)
        self.assertNotIn("collection_stage", self.trace)
        self.turn("2", ("rooms", "2", "2"))
        self.asked("check_in")
        self.assertEqual(self.trace["collection_stage"], "period")

    def test_active_collection_group_excludes_later_choices_and_dates(self):
        self.hotel(collection_steps=[ROOMS, DATES, PARTY])
        self.turn(TWO[2], TWO)
        self.asked("rooms")
        self.turn(THREE[2], THREE, ask="check_in")
        self.asked("rooms")
        self.assertEqual(self.trace["collection_stage"], "stay")

    def test_unfinished_period_stays_ahead_of_room_priority(self):
        self.hotel(collection_steps=[ROOMS, DATES], question_order=["rooms"])
        self.turn("С 10 по 12 февраля, два взрослых", TWO, ask="check_in")
        self.asked("check_in")
        self.turn(THREE[2], THREE)
        self.asked("check_in")
        self.assertEqual(self.trace["collection_stage"], "period")
        self.assertEqual(self.case().fields, {"adults": 3})

    def test_private_field_still_requires_the_protected_form(self):
        config = self.admin.get(HOTEL).json()["config"]
        config["profile"]["fields"].append(dict(id="custom_slot", type="text", max_length=48,
            title="Extra", required=["search", "quote"]))
        self.configure(config)
        self.open()
        self.waiting_for_rooms()
        self.turn(THREE[2], THREE)
        self.asked("check_in")
        result = self.turn("один номер, 2027-03-05 / 2027-03-07", ("rooms", "1", "один номер"),
                           ("check_in", "2027-03-05", "2027-03-05"), ("check_out", "2027-03-07", "2027-03-07"))
        self.assertEqual(result["missing"], ["custom_slot"])
        self.assertIn("форм", result["reply"])
        self.assertNotIn("custom_slot", str(self.packet(0)))
        self.assertNotIn("question", self.case().focus)
        self.assertNotIn("deferred_question", self.trace)

    def test_mandatory_recheck_takes_precedence_over_question_history(self):
        self.waiting_for_rooms()
        case = self.case()
        case.focus["recheck"] = ["children_ages"]
        case.save(update_fields=["focus"])
        self.turn(THREE[2], THREE)
        self.asked("children_ages")

    def test_required_category_cannot_be_postponed_by_unrelated_correction(self):
        self.send(command("quote", fields={"adults": 2, "category": "Twin"}))
        self.send(command("quote", fields={"category": None}))
        self.assertEqual(self.case().focus["required_choice"], "category")
        self.turn(THREE[2], THREE)
        self.asked("category")

    def test_explicit_rate_keeps_ordinary_collection_and_does_not_issue_an_offer(self):
        self.hotel(collection_steps=[ROOMS, DATES, PARTY])
        self.send(command("quote", fields={"adults": 2}, rate_id="rate-a"))
        self.assertEqual(self.case().focus["question"]["key"], "rooms")
        self.turn(THREE[2], THREE)
        self.asked("rooms")
        self.assertEqual(self.case().focus["pending_rate"]["id"], "rate-a")

    def test_last_missing_field_is_still_requested_after_correction(self):
        self.send(command("quote", fields=dict(adults=2, children_ages="none",
                  check_in="2027-03-05", check_out="2027-03-07")))
        self.assertEqual(self.case().focus["question"]["key"], "rooms")
        result = self.turn(THREE[2], THREE)
        self.asked("rooms")
        self.assertEqual(result["missing"], ["rooms"])

    def test_expired_room_question_no_longer_binds_a_short_answer(self):
        self.waiting_for_rooms()
        self.now.return_value += timedelta(seconds=900)
        self.turn(THREE[2], THREE)
        self.assertEqual(self.packet(0)["asked"], [])
        self.asked("check_in")

    def test_sport_preserves_participant_question_only_after_exhausting_choices(self):
        self.open("sport")
        yoga = ("service", "yoga", "yoga")
        self.turn("yoga", yoga)
        self.asked("kind")
        self.turn("swimming", ("service", "swimming", "swimming"))
        self.asked("participants")
        before = self.case().focus["question"]
        self.kept(self.turn("yoga", yoga), before)
        self.turn("2", ("participants", "2", "2"))
        self.assertEqual(self.packet(0)["asked"], ["participants"])
        self.assertEqual(self.case().fields, {"service": "yoga", "participants": 2})
        self.asked("kind")
