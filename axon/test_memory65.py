"""§3.2.1–6. HTTP conversation continuity and isolation of read-only calculations."""
import json
from datetime import timedelta

from django.test import SimpleTestCase, TestCase, override_settings

from . import studio
from .extensions.comparisons import history_entry
from .models import Conversation, Offer, Operation
from .test_api import command, NOW
from .test_intake64 import PreviewLab
from .test_model_transport import answer, change, response


class QuantityDispute(SimpleTestCase):
    def test_compact_request_requires_only_a_standalone_quantity_preview(self):
        from .core.model_transport import _quantity_preview
        packet = dict(quote_intake=True, fields=[dict(type="number")],
                      comparison=dict(price_preview=True, fields=["size"]))
        self.assertTrue(_quantity_preview(packet))
        for item in (dict(error="overlap"), dict(asked=["size"]), dict(origin="story"),
                     dict(recent_guide="topic"), dict(calendar={"start": "begin"}),
                     dict(fields=[dict(type="date")]), dict(clarification={"text":"prior"}),
                     dict(comparison=dict(packet["comparison"], awaiting_quantity=True)),
                     dict(comparison=dict(packet["comparison"], fields=["a", "b"]))):
            self.assertFalse(_quantity_preview(packet | item))

    def test_position_keys_follow_visible_order_without_changing_saved_options(self):
        from .core.alternatives import public_options
        view = dict(order=["original", "v3", "v4"], truncated=True,
                    options={"original": {}, "v3": {}, "v4": {}})
        self.assertNotIn("position_keys", public_options(view))
        visible = public_options(dict(view, pending_options=["v4", "v3"]))
        self.assertEqual(visible["position_keys"], {"1": "v4", "2": "v3"})
        self.assertNotIn("position_keys", view)
        self.assertNotIn("position_keys", public_options(dict(view, outside_chat=True)))

    def decide(self, text, excerpt, absolute, delta, third, *, reverse=False, **context):
        from .core.alternatives import decide
        view = dict(fields=["size"], options={"original": {"size": 3}},
                    recent="original", order=["original"], price_preview=True)
        view.update(context)
        packet = dict(text=text, comparison=view,
                      fields=[dict(id="size", type="number", min=1, max=10)])
        first, second = [answer("compare_en", [change("size", raw, excerpt)], "original")
                         for raw in (absolute, delta)]
        if reverse:
            first, second = second, first
        calls = []
        def reader(data):
            calls.append(data["comparison"].get("quantity_dispute", False))
            if len(calls) == 1:
                return second
            if isinstance(third, Exception):
                raise third
            return third
        result = decide(packet, first, reader)
        self.assertEqual(calls, [False, True] if result.attempts == 3 else [False])
        return result

    def test_signed_preview_checks_the_position_without_reinterpreting_the_count(self):
        from .core.alternatives import decide
        view = dict(price_preview=True, fields=["size"], recent="v1", order=["original", "v1", "v2"],
                    options={"original": {"size": 3}, "v1": {"size": 2}, "v2": {"size": 4}})
        def read(text, quote, source, raw, **context):
            packet = dict(text=text, comparison=view | context,
                          fields=[dict(id="size", type="number", min=1, max=10)])
            vote = answer("compare_en", [change("size", raw, quote)], source)
            result = decide(packet, vote, lambda _: vote)
            self.assertEqual(result.attempts, 2)
            return result.comparison

        text = "How much if one more friend joins the second group?"
        self.assertIsNone(read(text, "one more friend", "original", "+1"))
        self.assertIsNone(read(text, text, "v2", "+1"))
        self.assertIsNone(read(text, "one more friend", "v1", "+1", truncated=True))
        self.assertEqual(read(text, "one more friend", "v1", "+1").values, {"size": 3})
        self.assertEqual(read(text, text, "v1", "+1").values, {"size": 3})
        self.assertIsNone(read("Из второй группы один не сможет", "один не сможет", "v2", "-1"))
        self.assertIsNone(read("Экинчи топко дагы бир киши кошулса?", "дагы бир киши", "original", "+1"))
        self.assertIsNone(read("And the second group?", "second group", "v1", "+1"))
        self.assertEqual(read("And 1 more friend?", "1 more friend", "v1", "+1").values, {"size": 3})
        self.assertEqual(read("First time for 2 people", "2 people", "v1", "2").values, {"size": 2})
        self.assertEqual(read("One fewer in the first group", "One fewer", "answer:v1", "-1",
                              pending_options=["v1", "original"]).values, {"size": 1})

    def test_total_and_decrease_are_separate_roles(self):
        for clause, delta, role, expected in (
                ("What if 2 friends stay home", "-2", "decrease", 1),
                ("How much for 2 people in all", "+2", "total", 2)):
            vote = answer("quantity", [change(role, 2, clause)])
            result = self.decide(clause + "?", clause, "2", delta, vote, reverse=True)
            self.assertEqual(result.comparison.values, {"size": expected})
            self.assertEqual(result.attempts, 3)
            self.assertFalse(result.patch)

    def test_no_confirmation_no_calculation(self):
        clause = "What if one more friend joins"
        for vote in (answer("other", []), RuntimeError(),
                     answer("quantity", [change("decrease", 1, clause)]),
                     answer("quantity", [change("increase", 2, clause)]),
                     answer("quantity", [change("increase", True, clause)]),
                     answer("quantity", [change("increase", 1, "one more friend")]),
                     answer("quantity", [change("increase", 1, "a new person")]),
                     answer("quantity", [change("increase", 1, clause)], "original")):
            result = self.decide(clause + "?", "one more friend", "1", "+1", vote)
            self.assertEqual((result.reason, result.attempts), ("price_discussion", 3))
            self.assertIsNone(result.comparison)

    def test_staff_and_privacy_override_comparison(self):
        for intent, reason in (("privacy_en", "chat_privacy"), ("handoff", "model_handoff")):
            result = self.decide("One more friend?", "One more friend", "1", "+1", answer(intent, []))
            self.assertEqual((result.reason, result.attempts), (reason, 3))
            self.assertIsNone(result.comparison)

    def test_disputed_size_requires_a_single_base_and_one_explicit_number(self):
        for context in (dict(price_preview=False), dict(last_unpriced=True), dict(truncated=True),
                        dict(awaiting_quantity=True), dict(options={"original": {"size": 3}, "v1": {"size": 4}})):
            result = self.decide("One more friend?", "One more friend", "1", "+1", None, **context)
            self.assertIsNone(result.comparison)
            self.assertEqual(result.attempts, 2)
        for text in ("Another friend?", "One friend or two?"):
            result = self.decide(text, text, "1", "+1", None)
            self.assertIsNone(result.comparison)
            self.assertEqual(result.attempts, 2)


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Memory65(PreviewLab, TestCase):
    def start(self):
        self.config["assistant"]["review_changes"] = {"participants": "changed"}
        self.publish()
        reply = self.ask("How much for a yoga class for 3?", "en:price",
                         self.options + [change("participants", "3", "3")])
        self.assertIn("1 500 KGS", reply)

    def compare(self, text, source, count=None):
        changes = [] if count is None else [change("participants", str(count), f"{count} people")]
        vote = answer("compare_en", changes, source)
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(vote, voice="en:price")), response(vote),
                                response(answer("unchanged", []))]
        event = command("message", text=text)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(result["mode"], "auto", result)
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields, dict(service="yoga", kind="class", participants=3))
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())
        self.assertNotIn("displayed_option", self.chat.case.focus)
        self.packet = json.loads(json.loads(self.api.call_args_list[0].args[0])["input"])
        return result["reply"]

    def size(self, n):
        return self.compare(f"What about {n} people?", "original", n)

    def test_capacity_and_total_use_the_same_preview_without_selecting_a_slot(self):
        self.start()
        reply = self.compare("Is there space for 4 people and what would it cost?", "original", 4)
        self.assertIn("room for 4", reply)
        self.assertIn("2 000 KGS", reply)
        self.assertNotIn("session_id", self.chat.case.fields)
        self.assertNotIn("room for 5", self.size(5))

    def test_unchanged_cannot_validate_an_incorrect_position_in_another_language(self):
        self.start()
        self.size(2)
        self.size(4)
        for language in ("Экинчи вариантты көрсөтүңүзчү", "Покажите второй вариант"):
            with self.subTest(text=language):
                self.assertNotIn("KGS", self.compare(language, "v2"))
        self.assertIn("1 000 KGS", self.compare("Show the second option", "v1"))

    def test_draft_review_never_overrides_a_privacy_veto(self):
        self.start()
        self.size(2)
        vote = answer("compare_en", [], "v1")
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(vote, voice="en:price")), response(vote),
                                response(answer("privacy_en", []))]
        text = "Show me the second option in my colleague’s other chat."
        event = command("message", text=text)
        reply = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(json.loads(json.loads(self.api.call_args.args[0])["input"]), {"text": text})
        self.assertNotIn("KGS", reply["reply"])
        self.assertNotIn("room for", reply["reply"])
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_shortage_uses_the_live_class_stock_and_keeps_the_original_group(self):
        self.config["catalog"]["yoga-class"]["stock"] = 5
        self.start()
        before = self.chat.case.focus["session_preview"]["at"]
        self.now.return_value = NOW + timedelta(seconds=60)
        self.assertIn("2 500 KGS", self.size(5))
        reply = self.compare("Will 6 people fit?", "original", 6)
        self.assertIn("room for 5", reply)
        self.assertIn("group of 6", reply)
        self.assertNotIn("KGS", reply)
        self.assertEqual(self.chat.case.focus["session_preview"]["at"], before)
        self.assertIn("1 500 KGS", self.compare("And the first option?", "original"))
        self.assertEqual(self.packet["comparison"]["order"], ["original", "v1"])

    def test_unavailable_source_is_not_evidence_of_a_shortage(self):
        self.start()
        with override_settings(AXON_FIXTURES=False):
            reply = self.size(5)
        self.assertIn("can’t confirm", reply)
        self.assertNotIn("KGS", reply)
        self.assertTrue(self.chat.case.focus["session_preview"]["last_unpriced"])
        self.assertNotIn("review_option", self.chat.case.focus)

    def test_multiple_rates_cannot_prove_remaining_places(self):
        # Only the original rate can accommodate three. Both belong to this class.
        self.config["catalog"]["second"] = dict(self.config["catalog"]["yoga-class"], stock=2)
        self.start()
        reply = self.size(5)
        self.assertIn("can’t confirm", reply)
        self.assertNotIn("KGS", reply)

    def test_remember_each_success_once_over_an_unavailable_group(self):
        self.start()
        self.assertIn("1 000 KGS", self.size(2))
        self.assertIn("2 000 KGS", self.size(4))
        reply = self.size(5)
        self.assertNotIn("KGS", reply)
        self.assertIn("room for 4", reply)
        self.assertIn("1 000 KGS", self.compare("How much was the second option?", "v1"))
        view = self.packet["comparison"]
        self.assertTrue(view["last_unpriced"])
        self.assertEqual(view["order"], ["original", "v1", "v2"])
        self.assertEqual(view["position_keys"], {"1": "original", "2": "v1", "3": "v2"})
        from .core.model_transport import _QUANTITY_PREVIEW
        primary, blind = [json.loads(call.args[0]) for call in self.api.call_args_list[:2]]
        self.assertIn(_QUANTITY_PREVIEW, primary["instructions"])
        self.assertLess(len(self.api.call_args_list[0].args[0]), 12500)
        self.assertEqual(json.loads(blind["input"])["comparison"], view)
        self.assertNotIn("facts", json.loads(blind["input"]))
        self.assertEqual(view["recent"], "v2")
        self.assertIn("1 500 KGS", self.compare("And the first option?", "original"))
        self.assertEqual(self.packet["comparison"]["recent"], "v1")
        self.assertIn("2 000 KGS", self.compare("And the third option?", "v2"))
        self.assertEqual(self.packet["comparison"]["order"], view["order"])
        self.assertIn("1 000 KGS", self.size(2))
        self.assertEqual(self.chat.case.focus["session_preview"]["serial"], 2)

    def test_compact_comparison_keeps_the_consultation_in_a_published_profile(self):
        from pathlib import Path
        from .core.model_transport import _QUANTITY_PREVIEW, _GUIDE
        guides = json.loads(Path(__file__).with_name("examples").joinpath("guides26.json").read_bytes())["sport"]
        self.config["assistant"]["guides"] = guides
        self.start()
        self.assertIn("1 000 KGS", self.size(2))
        body = json.loads(self.api.call_args_list[0].args[0])
        self.assertLess(len(self.api.call_args_list[0].args[0]), 13000)
        self.assertIn(_QUANTITY_PREVIEW, body["instructions"])
        self.assertIn(_GUIDE, body["instructions"])
        self.assertIn("consult", body["text"]["format"]["schema"]["properties"]["intent"]["enum"])
        vote = answer("consult", [], "service@ru")
        self.api.side_effect = [response(dict(vote, voice="ru")), response(vote)]
        result = self.send(command("message", text="А чем отличаются йога и плавание?"))
        self.assertEqual(result.get("reply"), guides["service"]["answers"]["ru"])
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_one_omitted_total_needs_a_full_breakdown(self):
        self.start()
        self.size(2)
        text = "Подождите, ещё двое хотят с нами. Если нас всего четверо, сколько тогда?"
        empty = answer("compare_ru", [], "original")
        full = answer("compare_ru", [change("participants", "4", "нас всего четверо")], "original")
        proof = answer("breakdown", [change("increase", 2, "двое"), change("total", 4, "четверо")])
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(empty, voice="ru:price")), response(full), response(proof)]
        event = command("message", text=text)
        self.assertIn("2 000 KGS", self.send(event)["reply"])
        self.assertEqual(self.api.call_count, 3)
        self.assertTrue(self.send(event)["duplicate"])
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_omitted_total_cannot_use_conflicting_direction_or_private_request(self):
        from .core.alternatives import decide
        view = dict(price_preview=True, fields=["qty"], recent="v1",
                    options={"original":{"qty":3}, "v1":{"qty":2}}, order=["original", "v1"])
        packet = dict(text="Two more, how much for four in all?", comparison=view,
                      fields=[dict(id="qty", type="number", min=1, max=9)])
        empty = answer("compare_en", [], "original")
        full = answer("compare_en", [change("qty", "4", "four in all")], "original")
        for third in (answer("other", []), answer("privacy_en", []), answer("breakdown", [
                change("decrease", 2, "Two"), change("total", 4, "four")])):
            reads = iter((empty, third))
            result = decide(packet, full, lambda _: next(reads))
            self.assertEqual(result.attempts, 3)
            self.assertTrue(result.comparison is None or result.comparison.confirm_only)
            self.assertEqual(bool(result.privacy_language), third["intent"] == "privacy_en")
        view["recent"] = "original"
        packet["text"] = "One more in the second group, how much for four in all?"
        result = decide(packet, full, lambda _: empty)
        self.assertEqual(result.attempts, 2)
        self.assertTrue(result.comparison is None or result.comparison.confirm_only)

    def test_explicit_change_and_total_must_match_most_recent_group(self):
        self.start()
        self.size(2)
        text = "Подождите, ещё двое хотят с нами. Если нас всего четверо, сколько тогда?"
        def vote(phrase):
            return answer("compare_ru", [change("participants", "4", phrase)], "original")
        first = response(dict(vote("четверо"), voice="ru:price"))
        second = response(vote("нас всего четверо"))
        proof = answer("breakdown", [change("increase", 2, "двое"), change("total", 4, "четверо")])
        self.api.side_effect = [first, second, response(proof)]
        event = command("message", text=text)
        self.assertIn("2 000 KGS", self.send(event)["reply"])
        self.assertTrue(self.send(event)["duplicate"])
        packet = json.loads(json.loads(self.api.call_args.args[0])["input"])
        self.assertEqual(packet, {"text": text, "previous_quantity": 2})
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_inconsistent_total_cannot_choose_a_convenient_group(self):
        self.start()
        self.size(2)
        self.api.reset_mock(side_effect=True)
        vote = answer("compare_ru", [change("participants", "4", "четверо")], "original")
        self.api.side_effect = [response(dict(vote, voice="ru:price")), response(vote)]
        reply = self.send(command("message", text="Ещё один к нам, всего четверо, сколько тогда?"))
        self.assertNotIn("KGS", reply.get("reply") or "")
        self.assertEqual(self.api.call_count, 2)

    def test_wrong_relative_base_after_shortage_and_recall_never_prices_the_wrong_group(self):
        self.start()
        self.assertIn("1 000 KGS", self.size(2))
        self.assertIn("2 000 KGS", self.size(4))
        self.assertIn("room for 4", self.size(5))
        self.assertIn("1 000 KGS", self.compare("How much was the second option?", "v1"))
        vote = answer("compare_en", [change("participants", "+1", "one more friend")], "original")
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(vote, voice="en:price")), response(vote)]
        event = command("message", text="How much if one more friend joins the second group?")
        self.assertNotIn("KGS", self.send(event)["reply"])
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.api.call_count, 2)
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.focus["session_preview"]["recent"], "v1")
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_verified_absolute_size_does_not_need_a_second_base_label(self):
        self.start()
        changes = [change("participants", "2", "вдвоём")]
        for key in ("original", ""):
            first = answer("compare_ru", changes, key)
            other = answer("compare_ru", changes, "" if key else "original")
            proof = answer("number", [change("magnitude", 2, "вдвоём")])
            self.api.side_effect = [response(dict(first, voice="ru:price")), response(other), response(proof)]
            result = self.send(command("message", text="А если только вдвоём?"))
            self.assertIn("1 000 KGS", result["reply"])
            self.chat.refresh_from_db()
            self.assertEqual(self.chat.case.fields["participants"], 3)
            self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_disputed_magnitude_uses_only_the_current_text_for_the_role(self):
        self.start()
        text = "Дагы бир досум кошулсачы, жалпы канча болот?"
        first = answer("compare_ky", [change("participants", "1", "бир досум кошулсачы")], "original")
        second = answer("compare_ky", [change("participants", "+1", "бир досум")], "original")
        third = answer("quantity", [change("increase", 1, "Дагы бир досум кошулсачы")])
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(first, voice="ky:price")), response(second), response(third)]
        event = command("message", text=text)
        self.assertIn("2 000 KGS", self.send(event)["reply"])
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.api.call_count, 3)
        last = json.loads(self.api.call_args_list[2].args[0])
        self.assertEqual(json.loads(last["input"]), {"text": text})
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_inferred_total_needs_a_second_signed_read(self):
        self.start()
        text = "Дагы бир досум кошулсачы, жалпы канча болот?"
        delta = answer("compare_ky", [change("participants", "+1", "Дагы бир досум кошулсачы")], "original")
        total = answer("compare_ky", [change("participants", "4", "Дагы бир досум")], "original")
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(delta, voice="ky:price")), response(total), response(delta)]
        event = command("message", text=text)
        reply = self.send(event)
        self.assertIn("2 000 KGS", reply["reply"])
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(self.api.call_args_list[1].args[0], self.api.call_args_list[2].args[0])
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_cropped_increment_is_not_proof_of_a_larger_group(self):
        self.start()
        text = "Дагы бир досум кошулсачы, жалпы канча болот?"
        first = answer("compare_ky", [change("participants", "1", "бир досум кошулсачы")], "original")
        second = answer("compare_ky", [change("participants", "+1", "бир досум")], "original")
        third = answer("quantity", [change("increase", 1, "бир досум")])
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(first, voice="ky:price")), response(second), response(third)]
        self.assertNotIn("KGS", self.send(command("message", text=text))["reply"])
        self.assertEqual(self.api.call_count, 3)
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_disputed_delta_not_a_price(self):
        self.start()
        delta = answer("compare_en", [change("participants", "+1", "one more friend")], "original")
        total = answer("compare_en", [change("participants", "4", "one more friend")], "original")
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(total, voice="en:price")), response(delta), response(total)]
        result = self.send(command("message", text="What if one more friend joins?"))
        self.assertEqual(self.api.call_count, 3)
        self.assertEqual(result["mode"], "auto")
        self.assertNotIn("KGS", result["reply"])
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_missing_base_cannot_authorize_relative_or_disputed_prices(self):
        from .core.alternatives import _absolute_preview
        view = dict(price_preview=True, fields=["qty"], options={"original": {"qty": 2}})
        for a,b in (("+1","+1"), ("2","3"), ("-1","-1"), ("","")):
            first = answer("compare_ru", [change("qty", a, "x")] if a else [], "original")
            other = answer("compare_ru", [change("qty", b, "x")] if b else [], "")
            self.assertEqual(_absolute_preview(view, first, other), (first, other))

    def test_wrong_position_even_if_two_readers_agree(self):
        self.start()
        self.size(2)
        self.size(4)
        self.assertNotIn("KGS", self.compare("How much was the second option?", "v2"))
        self.assertIn("1 000 KGS", self.ask("2", "keep", [change("participants", "2", "2")]))
        self.assertEqual(self.chat.case.fields["participants"], 3)

    def test_actual_edit_is_still_reviewed(self):
        self.start()
        self.expect_edit_review()

    def two_unclear_references(self):
        self.start()
        self.size(2)
        for text in ("Which price?", "What's that one again?"):
            self.assertNotIn("KGS", self.compare(text, "ambiguous"))
        self.assertTrue(self.chat.case.focus["session_preview"]["unresolved"])

    def test_edit_after_two_unclear_references_is_still_reviewed(self):
        self.two_unclear_references()
        self.expect_edit_review()

    def test_bare_quantity_after_two_unclear_references_stays_read_only(self):
        self.two_unclear_references()
        self.assertIn("1 000 KGS", self.ask("2", "keep", [change("participants", "2", "2")]))
        self.assertEqual(self.chat.case.fields["participants"], 3)

    def test_spoken_quantity_after_unclear_references_is_not_an_edit(self):
        self.two_unclear_references()
        self.assertIn("1 000 KGS", self.ask("Двое.", "ru", [change("participants", "2", "Двое")]))
        self.assertEqual(self.chat.case.fields["participants"], 3)

    def expect_edit_review(self):
        vote = answer(changes=[change("participants", "2", "2")])
        self.api.side_effect = [response(dict(vote, voice="en")), response(vote)]
        result = self.send(command("message", text="Change my group to 2 please"))
        self.assertNotEqual(result["mode"], "auto")
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Operation.objects.exists())

    def test_legacy_overwritten_position_is_not_reused(self):
        self.start()
        case = self.chat.case
        case.focus["session_preview"].update(truncated=True, latest=4, recent="v1")
        case.save(update_fields=["focus"])
        self.assertNotIn("KGS", self.compare("How much was the second option?", "v1"))
        self.assertTrue(self.packet["comparison"]["truncated"])
        self.assertNotIn("position_keys", self.packet["comparison"])
        self.assertIn("1 500 KGS", self.compare("How much was the first option?", "original"))
        self.assertIn("2 000 KGS", self.size(4))
        self.assertTrue(self.packet["comparison"]["truncated"])

    def test_group_sizes_stay_in_the_same_chat_after_preview_expiry(self):
        self.start()
        self.now.return_value = NOW + timedelta(seconds=899)
        self.assertIn("1 000 KGS", self.size(2))
        self.assertEqual(self.chat.case.focus["session_preview"]["at"], int(NOW.timestamp()))
        self.now.return_value = NOW + timedelta(seconds=900)
        self.api.reset_mock(side_effect=True)
        self.api.return_value = response(dict(answer("clarify", [], "session_id"), voice="en"))
        self.send(command("message", text="And the second option?"))
        packet = json.loads(json.loads(self.api.call_args_list[0].args[0])["input"])
        self.assertEqual(packet["comparison"]["order"], ["original", "v1"])
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.open("sport")
        self.assertFalse(Conversation.objects.get(pk=self.path.split("/")[-1]).case.focus)

    def test_republication_invalidates_estimate(self):
        self.start()
        self.config["catalog"]["yoga-class"]["unit"] = "700.00"
        studio.change(self.org, self.actor, "sport", dict(action="save", revision=4, config=self.config))
        studio.change(self.org, self.actor, "sport", dict(action="publish", revision=5))
        self.api.reset_mock(side_effect=True)
        self.api.return_value = response(dict(answer("clarify", [], "session_id"), voice="en"))
        self.send(command("message", text="And the second option?"))
        packet = json.loads(json.loads(self.api.call_args_list[0].args[0])["input"])
        self.assertTrue(packet["comparison"]["recheck"])
        self.assertEqual(packet["comparison"]["order"], ["original"])
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.assertFalse(Operation.objects.exists() or Offer.objects.exists())

    def test_republication_between_request_and_response(self):
        self.start()
        vote = answer("compare_en", [change("participants", "2", "2 people")], "original")
        def votes():
            self.config["catalog"]["yoga-class"]["unit"] = "700.00"
            studio.change(self.org, self.actor, "sport", dict(action="save", revision=4, config=self.config))
            studio.change(self.org, self.actor, "sport", dict(action="publish", revision=5))
            yield response(dict(vote, voice="en:price"))
            yield response(vote)
        self.api.side_effect = votes()
        result = self.send(command("message", text="What about 2 people?"))
        self.assertNotIn("KGS", result["reply"])
        self.chat.refresh_from_db()
        self.assertNotIn("review_option", self.chat.case.focus)
        self.assertEqual(self.chat.case.focus["session_preview"]["original"], 3)
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Operation.objects.exists() or Offer.objects.exists())

    def test_history_bound_and_stable_keys(self):
        h = {}
        for i in range(1, 13):
            h = history_entry(h, None, {"quantity": i})
        self.assertEqual(set(h["items"]), {"v10", "v11", "v12"})
        self.assertEqual(h["recent"], "v12")
        self.assertEqual(h["serial"], 12)

    def test_out_of_order_details_keep_cost_purpose(self):
        self.publish()
        self.ask("What is the price for yoga?", "en:price", self.options[:1])
        before = self.chat.case.focus["question"]
        self.now.return_value = NOW + timedelta(seconds=60)
        if before["key"] == "kind":
            self.ask("There are 3 of us", "en", [change("participants", "3", "3")])
            last = ("A class", self.options[1:])
        else:
            self.ask("A class", "en", self.options[1:])
            last = ("There are 3 of us", [change("participants", "3", "3")])
        self.assertEqual(self.chat.case.focus["question"]["price_since"], before["at"])
        reply = self.ask(last[0], "en", last[1])
        self.assertIn("1 500 KGS", reply)
        self.assertNotIn("?", reply)
        self.assertNotIn("displayed_option", self.chat.case.focus)

    def test_one_message_all_spoken_inputs_including_individual_attribute(self):
        from pathlib import Path
        self.configure(json.loads((Path(__file__).resolve().parents[1] /
                                   "outputs/pilot/profile51-family.json").read_bytes()))
        self.open()
        self.chat = Conversation.objects.get(pk=self.path.split("/")[-1])
        text = "Добрый вечер! Мы с мужем и дочкой, ей шесть, хотим завтра приехать на пару ночей. Во сколько обойдётся один Twin на всех?"
        reply = self.ask(text, "ru:price", [
            change("check_in", "@D1", "завтра"), change("check_out", "@N2", "пару ночей"),
            change("adults", "2", "Мы с мужем"), change("children_ages", "6", "шесть"),
            change("rooms", "1", "один"), change("category", "Twin", "Twin")])
        self.assertIn("13 400 KGS", reply)
        self.assertEqual(self.chat.case.fields["children_ages"], "6")

    def test_hotel_cost_inquiry_with_a_detour(self):
        from pathlib import Path
        config = json.loads((Path(__file__).resolve().parents[1] / "outputs/pilot/profile51-family.json").read_bytes())
        self.configure(config)
        self.open()
        self.chat = Conversation.objects.get(pk=self.path.split("/")[-1])
        def step(text, changes, voice="ru", intent="update"):
            vote = answer(intent, changes)
            self.api.reset_mock(side_effect=True)
            self.api.side_effect = [response(dict(vote, voice=voice)), response(vote), response(vote)]
            result = self.send(command("message", text=text))
            self.assertEqual(result["mode"], "auto", result)
            self.chat.refresh_from_db()
            return result["reply"]
        step("Сколько выйдет Twin с 21.12.2026 по 23.12.2026 на 2 взрослых?", [
            change("adults", "2", "2 взрослых"),
            change("category", "Twin", "Twin"),
            change("check_in", "2026-12-21", "21.12.2026"),
            change("check_out", "2026-12-23", "23.12.2026")], "ru:price")
        self.assertTrue(self.chat.case.focus["question"]["price_inquiry"])
        self.assertEqual(self.chat.case.focus["question"]["key"], "children_ages")
        self.now.return_value = NOW + timedelta(seconds=50)
        step("Номер один", [change("rooms", "1", "Номер один")], intent="supplement")
        held = self.chat.case.focus["question"]
        self.assertTrue(held.get("deferred"), held)
        self.assertEqual(held["price_since"], int(NOW.timestamp()))
        reply = step("Дочке 6", [change("children_ages", "6", "6")])
        self.assertIn("13 400 KGS", reply)
        self.assertTrue(reply.endswith("Это предварительный расчёт."), reply)
        self.assertFalse(Operation.objects.exists())

    def test_spoken_attribute_survives_citation_repair_but_not_changed_values(self):
        from pathlib import Path
        self.configure(json.loads((Path(__file__).resolve().parents[1] /
                                   "outputs/pilot/profile51-family.json").read_bytes()))
        text = "Мы с мужем и дочкой, ей шесть, хотим завтра приехать на пару ночей. Сколько за один Twin?"
        common = [change("check_in", "@D1", "завтра"), change("check_out", "@N2", "пару ночей"),
                  change("adults", "2", "Мы с мужем")]
        def vote(rooms, age):
            return response(dict(answer(changes=common + [change("children_ages", age, "ей шесть"),
                                                           change("rooms", "1", rooms),
                                                           change("category", "Twin", "Twin")]), voice="ru:price"))
        for age in ("6", "7"):
            self.open()
            self.api.reset_mock(side_effect=True)
            review = answer(changes=common + [change("children_ages", "6", "шесть"),
                                               change("rooms", "1", "один"), change("category", "Twin", "Twin")])
            self.api.side_effect = [vote("один Twin", "6"), vote("один", age), response(review)]
            result = self.send(command("message", text=text))
            self.assertEqual("13 400 KGS" in (result.get("reply") or ""), age == "6", result)
            if age != "6":
                self.assertNotIn("children_ages", self.guest.get(self.path).json()["fields"])
            self.assertLessEqual(self.api.call_count, 3)
            self.assertFalse(Operation.objects.exists())
