"""§§3.2.1–3.2.6. An old form cannot silently restore an option set aside in chat."""
from datetime import timedelta
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from . import test_alternatives53 as comparisons
from .core import count_proof, model_transport, openai_provider, reasoning
from .models import CaseEvent, Customer, Operation
from .test_api import Lab, accept, command
from .test_guard35 import read
from .test_intake64 import PreviewLab
from .test_quantity50 import packet, read as read_quantity
from .test_model_transport import answer, change, response


class QuantityEvidence(SimpleTestCase):
    def test_independent_count_never_sees_the_two_extractions(self):
        from functools import partial
        for text, expected, independent in (
                ("На троих", 3, answer("number", [change("magnitude", 3, "троих")])),
                ("Мы с мужем", 2, answer("members", [change("unit", 1, "Мы"), change("unit", 1, "мужем")]))):
            p = packet("sport", "participants", text)
            for guess in (expected, expected + 1):
                first = answer(changes=[change("participants", str(guess), text)])
                with patch.dict(os.environ, AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="fake"), patch.object(
                        openai_provider, "_post", side_effect=[response(first), response(first),
                                                             response(independent)]) as api:
                    result = reasoning.interpret(p, model_transport.propose, priced=True, verify=partial(
                        model_transport.review, complete=True, check_coverage=True))
                self.assertEqual(api.call_count, 3)
                sent = json.loads(json.loads(api.call_args_list[-1].args[0])["input"])
                self.assertEqual(set(sent), {"text", "scope", "question"})
                self.assertEqual(result.patch, {"participants": expected} if guess == expected else {})
                if guess != expected:
                    self.assertEqual(result.ask, "participants")

    def test_proof_cannot_reuse_or_invent_members(self):
        for words in (("Мы", "Мы"), ("Мы", "они"), ("Мы с мужем", "мужем")):
            proof = answer("members", [change("unit", 1, w) for w in words])
            self.assertFalse(count_proof.agrees(proof, "Мы с мужем", 2))

    def test_unsupported_counts_never_commit_a_guessed_answer(self):
        for profile, key in (("hotel", "adults"), ("sport", "participants")):
            for text in ("На троих", "Троих взрослых", "Троое взрослых", "Нас трео"):
                with self.subTest(profile=profile, text=text):
                    result = read_quantity(packet(profile, key, text), key, "2")
                    self.assertEqual((result.intent, result.ask, result.patch), ("clarify", key, {}))


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DraftReview(Lab, TestCase):
    before = comparisons.Comparisons.before
    ask = comparisons.Comparisons.ask
    pair = comparisons.Comparisons.pair
    prepare_action = comparisons.Comparisons.prepare_action

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="offline"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))
        fixture = Path(__file__).resolve().parents[1] / "outputs/pilot/profile51-family.json"
        self.configure(json.loads(fixture.read_bytes()))
        self.open()
        self.family = dict(check_in="2026-12-21", check_out="2026-12-23",
                           adults=2, rooms=1, children_ages="6", category="Twin")
        self.offer = self.issue(self.family)
        self.pair()

    def blocked(self, fields):
        state = self.before()
        contacts = list(Customer.objects.order_by("pk").values_list("contacts", flat=True))
        result = self.send(command("quote", fields=fields), 409)
        self.assertEqual(result["error"], "option_review_required")
        self.assertEqual(self.before(), state)
        self.assertEqual(contacts, list(Customer.objects.order_by("pk").values_list("contacts", flat=True)))
        detail = self.guest.get(self.path).json()
        self.assertTrue(detail["review_required"])
        self.assertIsNone(detail["offer"])
        self.assertEqual(detail["fields"], self.family)
        self.send(accept(self.offer), 409)
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        self.assertFalse(Operation.objects.exists())

    def test_partial_extension_cannot_restore_family_after_choice_of_couple(self):
        self.ask("Второй больше нравится, но пока не оформляйте", read("prefer_ru", "v1"))
        choose = self.prepare_action()
        self.blocked({"check_out": "2026-12-24", "contact": "lab@example.invalid"})
        fresh = self.send(choose)["offer"]
        self.assertEqual(fresh["total"], "15000.00")
        self.assertEqual(self.guest.get(self.path).json()["fields"],
                         dict(self.family, children_ages="none", check_out="2026-12-24"))
        self.assertFalse(Operation.objects.exists())
        request = accept(fresh)
        self.assertEqual(self.send(request)["stage"], "requested")
        self.assertTrue(self.send(request)["duplicate"])
        self.assertEqual(str(Operation.objects.get().offer_id), fresh["id"])

    def test_missing_year_cannot_reopen_retired_party(self):
        self.ask("Второй нам подходит", read("prefer_ru", "v1"))
        self.ask("Лучше с 10.03 по 13.03", read("clarify", ""), read("range", ""))
        detail = self.guest.get(self.path).json()
        self.assertTrue(detail["review_required"])
        self.assertIsNone(detail["offer"])
        self.send(accept(self.offer), 409)

    def test_partial_party_edit_cannot_restore_declined_duration(self):
        self.ask("Первый отпадает", read("decline_ru", "original"))
        self.blocked({"children_ages": "none"})

    def test_reconnect_restores_only_guest_pointer_then_consumes_it_once(self):
        self.ask("Выбираем второй, пока без оформления", read("prefer_ru", "v1"))
        expected = self.prepare_action()
        before = self.before()
        self.assertNotIn("choice_id", self.admin.get(self.path).json())
        for _ in range(2):
            detail = self.guest.get(self.path).json()
            self.assertEqual(detail["choice_id"], expected["choice_id"])
            self.assertTrue(detail["review_required"])
            self.assertIsNone(detail["offer"])
        self.assertEqual(before, self.before())
        self.assertEqual(self.api.call_count, 2)
        fresh = self.send(command("quote", choice_id=detail["choice_id"], case_id=detail["case_id"]))
        self.assertEqual(fresh["offer"]["total"], "15000.00")
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.send(expected, 409)
        self.assertFalse(Operation.objects.exists())

    def test_reconnect_does_not_extend_the_five_minute_window(self):
        self.ask("Выберем второй вариант", read("prefer_ru", "v1"))
        event = self.prepare_action()
        self.now.return_value += timedelta(seconds=299)
        self.assertEqual(self.guest.get(self.path).json()["choice_id"], event["choice_id"])
        self.now.return_value += timedelta(seconds=1)
        detail = self.guest.get(self.path).json()
        self.assertNotIn("choice_id", detail)
        self.assertTrue(detail["review_required"])
        self.send(event, 409)
        self.send(accept(self.offer), 409)

    def test_club_reconnect_rejects_partial_form_and_outdated_catalog(self):
        self.open("sport")
        original = self.issue(dict(comparisons.LESSON, participants=3))
        self.ask("А на четверых?", comparisons.option(
            "original", comparisons.change("participants", "4", "на четверых")), position=comparisons.magnitude(4, "четверых"))
        self.ask("Второй больше нравится", read("prefer_ru", "v1"))
        choice = self.prepare_action()
        self.send(command("quote", fields={"participants": 2}), 409)
        self.assertEqual(self.guest.get(self.path).json()["choice_id"], choice["choice_id"])
        comparisons.Comparisons.republish(self, "sport", "yoga-class", stock=3)
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.send(choice, 409)
        self.send(accept(original), 409)
        self.assertFalse(Operation.objects.exists())

    def test_unavailable_group_has_no_form_and_no_fallback_on_reconnect(self):
        self.open("sport")
        original = self.issue(dict(comparisons.LESSON, participants=3))
        self.ask("А на пятерых?", comparisons.option(
            "original", comparisons.change("participants", "5", "на пятерых")), position=comparisons.magnitude(5, "пятерых"))
        self.ask("Мне нравится второй вариант", read("prefer_ru", "v1"))
        self.assertNotIn("choice_id", self.last_result)
        detail = self.guest.get(self.path).json()
        self.assertNotIn("choice_id", detail)
        self.assertIsNone(detail["offer"])
        self.send(accept(original), 409)

    def test_fresh_complete_choice_can_be_quoted_without_consent(self):
        self.ask("Первый отпадает", read("decline_ru", "original"))
        fields = dict(self.family, children_ages="none", check_out="2026-12-25")
        fresh = self.issue(fields)
        self.assertNotEqual(fresh["id"], self.offer["id"])
        self.assertEqual(fresh["total"], "20000.00")
        self.assertEqual(self.guest.get(self.path).json()["fields"], fields)
        self.send(accept(self.offer), 409)
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        self.assertFalse(Operation.objects.exists())


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SessionReview(PreviewLab, TestCase):
    def start(self):
        self.publish()
        self.ask("How much for a yoga class for 3?", "en:price",
                 self.options + [change("participants", "3", "3")])
        return self.action()

    def action(self):
        state = self.guest.get(self.path).json()
        return command("quote", case_id=state["case_id"], choice_id=state["choice_id"])

    def compare(self, size):
        text = f"What about {size} people?"
        vote = answer("compare_en", [change("participants", str(size), f"{size} people")], "original")
        self.api.side_effect = [response(dict(vote, voice="en:price")), response(vote)]
        event = command("message", text=text)
        reply = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.guest.get(self.path).json()["fields"]["participants"], 3)
        self.assertFalse(Operation.objects.exists() or comparisons.Offer.objects.exists())
        return reply

    def test_slow_read_anchors_form_to_reply_and_repeated_group_has_a_next_step(self):
        self.publish()
        vote = answer(changes=self.options + [change("participants", "3", "3")])
        def readings():
            self.now.return_value += timedelta(seconds=8)
            yield response(dict(vote, voice="en:price"))
            yield response(vote)
        self.api.side_effect = readings()
        result = self.send(command("message", text="Price for yoga class for 3?"))
        self.assertEqual(result["choice_id"], self.action()["choice_id"])
        self.compare(4)
        reply = self.compare(4)
        self.assertIn("before sending", reply["reply"])
        self.assertEqual(reply["choice_id"], self.action()["choice_id"])

    def test_only_selected_group_reaches_the_verified_form(self):
        old = self.start()
        choice = self.compare(4)
        self.assertNotIn(old["choice_id"], str(self.api.call_args_list))
        self.assertNotIn("choice_id", self.admin.get(self.path).json())
        self.send(old, 409)
        current = self.action()
        self.assertEqual(current["choice_id"], choice["choice_id"])
        self.send(dict(current, fields={"participants": 1}), 400)
        fresh = self.send(current)["offer"]
        self.assertTrue(self.send(current)["duplicate"])
        self.assertEqual(fresh["total"], "2000.00")
        self.assertEqual(fresh["calculation"]["quantity"], 4)
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(self.send(accept(fresh))["stage"], "requested")
        self.assertEqual(Operation.objects.count(), 1)

    def test_expiry_runs_from_original_session_not_the_last_comparison(self):
        self.start()
        self.now.return_value += timedelta(seconds=295)
        self.compare(4)
        event = self.action()
        self.now.return_value += timedelta(seconds=5)
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.send(event, 409)

    def test_old_session_form_cannot_revive_another_size(self):
        self.start()
        self.compare(4)
        stale = command("quote", fields={"session_id": "slot-1"})
        self.assertEqual(self.send(stale, 409)["error"], "option_review_required")
        self.compare(5)
        self.assertEqual(self.send(stale, 409)["error"], "option_review_required")
        explicit = self.issue({"session_id": "slot-1", "participants": 2})
        self.assertEqual(explicit["total"], "1000.00")
        self.assertFalse(Operation.objects.exists())

    def test_no_unavailable_choice_or_previous_pointer(self):
        old = self.start()
        self.assertNotIn("choice_id", self.compare(5))
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.send(old, 409)

    def test_review_policy_blocks_direct_preparation_of_changed_group(self):
        self.config["assistant"]["review_changes"] = {"participants": "changed"}
        self.start()
        self.assertNotIn("choice_id", self.compare(4))
        self.assertNotIn("choice_id", self.guest.get(self.path).json())

    def test_republication_invalidates_unsubmitted_price_preview(self):
        old = self.start()
        comparisons.Comparisons.republish(self, "sport", "yoga-class", stock=1)
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.send(old, 409)
        self.assertFalse(Operation.objects.exists() or comparisons.Offer.objects.exists())
