"""3.2.1, 3.2.3–5. Real workflow with only provider and delivery HTTP substituted."""
from datetime import timedelta
import json
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_consult_reply26, test_explicit_rate
from .core import model_transport, openai_provider, reasoning
from .models import Case, Offer, Operation
from .test_api import Lab, accept, command
from .test_channel_cases import ChannelCaseSetup
from .test_model_transport import answer, change, packet, response


def wire(call):
    return json.loads(json.loads(call.args[0])["input"])


class NeutralReview(TestCase):
    def test_a_negative_after_a_guide_cannot_be_saved_by_one_reader_even_without_pricing(self):
        data = packet(text="Не хочу указывать", fields=[
            {"id": "detail", "title": "Состав", "type": "text", "codes": ["none"], "max_length": 50},
            {"id": "count", "title": "Число", "type": "number", "min": 1, "max": 5}],
            asked=["count"], missing=["count","detail"], field_guidance={},
            recent_guide="detail", guides={"detail": {"scope": "Состав", "languages": ["ru"]}})
        first = answer(changes=[change("detail", "none", data["text"])])
        with patch.dict("os.environ", AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="fake"), patch.object(
                openai_provider, "_post", side_effect=[response(first), response(answer("clarify", []))]) as http:
            result = reasoning.interpret(data, model_transport.propose, verify=model_transport.review)
        self.assertEqual((result.intent, result.patch), ("handoff", {}))
        self.assertEqual(http.call_count, 2)
        second = wire(http.call_args)
        self.assertNotIn("recent_guide", second)
        self.assertNotIn("guides", second)
        self.assertEqual(second["asked"], ["count"])
        self.assertEqual({s["id"] for s in second["fields"]}, {"count", "detail"})


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class GuideScope(ChannelCaseSetup, Lab, TestCase):
    consult = test_consult_reply26.ConsultationReplies.consult

    def setUp(self):
        super().setUp()
        from .test_api import HOTEL
        config = self.admin.get(HOTEL).json()["config"]
        config["assistant"]["guides"] = {
            "children_ages": {"scope": "Возраст детей", "answers": {"ru": "Возраст указывают в полных годах."}}}
        self.configure(config)

    def test_delivered_guide_can_anchor_a_new_statement_once(self):
        self.consult()
        self.deliver("advice")
        text = "Балдар барбайт экен."
        chat = self.receive("update", text, answer(changes=[change("children_ages", "none", text)]))
        self.assertEqual(self.packet()["recent_guide"], "children_ages")
        self.assertNotIn("в полных годах", str(self.packet()))
        self.assertNotIn("children_ages", self.packet()["asked"])
        self.assertEqual(chat.case.fields, {"adults": 2, "children_ages": "none"})
        self.assertNotIn("last_guide", chat.case.focus)
        self.assertEqual(self.model.call_count, 2)
        self.assertNotIn("recent_guide", wire(self.model.call_args_list[1]))

    def test_undelivered_response_not_used(self):
        self.consult()
        self.receive("pause", "Пока подождите", answer("pause", []))
        self.assertNotIn("recent_guide", self.packet())

    def test_guide_expires_at_fifteen_minutes(self):
        self.consult()
        self.deliver("advice")
        self.receive("late", "Пока подождите", answer("pause", []), delay=899)
        self.assertNotIn("recent_guide", self.packet())

    def test_direct_request_for_staff_wins_without_a_second_read(self):
        self.consult()
        self.deliver("advice")
        chat = self.receive("help", "Без детей. Соедините с человеком", answer("handoff", []))
        self.assertEqual(self.packet()["recent_guide"], "children_ages")
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, {"adults": 2})
        self.assertEqual(self.model.call_count, 1)

    def test_short_reply_not_bound_to_guide(self):
        self.consult()
        self.deliver("advice")
        self.receive("bare", "2", answer("clarify", []))
        self.assertNotIn("recent_guide", self.packet())

    def test_pause_consumes_guide_without_modifying_facts(self):
        self.consult()
        self.deliver("advice")
        chat = self.receive("later", "Дайте минуту", answer("pause", []))
        self.assertEqual(self.packet()["recent_guide"], "children_ages")
        self.assertNotIn("last_guide", chat.case.focus)
        self.assertEqual(chat.case.fields, {"adults": 2})


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DraftEstimate(Lab, TestCase):
    grant = test_explicit_rate.ExplicitRate.grant
    start = test_explicit_rate.ExplicitRate.start

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
            AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="synthetic-only"))
        self.http = self.enterContext(patch.object(openai_provider, "_post"))

    def test_correction_only_discloses_stage_both_times(self):
        old = self.start()
        self.http.return_value = response(answer(changes=[change("check_out", "2027-02-02", "2027-02-02")]))
        result = self.send(command("message", text="Новый выезд 2027-02-02, пересчитайте"))
        self.assertEqual(self.http.call_count, 2)
        for call in self.http.call_args_list:
            data = wire(call)
            self.assertIs(data["draft_quote"], True)
            self.assertNotIn("quote_intake", data)
            self.assertNotIn("offer_id", data)
            self.assertNotIn(old["total"], str(data))
        self.assertEqual(result["offer"]["total"], "15000.00")
        self.send(accept(old), 409)
        self.assertFalse(Operation.objects.exists())

    def test_first_quote_collects_facts_without_granting_action_authority(self):
        self.http.return_value = response(answer(changes=[change("adults", "2", "Два взрослых")]))
        result = self.send(command("message", text="Два взрослых, сколько будет стоить?"))
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(Case.objects.get().fields, {"adults": 2})
        self.assertEqual(self.http.call_count, 2)
        first, second = self.http.call_args_list
        self.assertIs(wire(first)["quote_intake"], True)
        self.assertNotIn("quote_intake", wire(second))
        self.assertNotIn("draft_quote", wire(first))
        from .core import addressing, chat_privacy, initial_read
        instructions = json.loads(first.args[0])["instructions"]
        self.assertIn(initial_read._PRIMARY, instructions)
        self.assertIn(initial_read._COMMON, instructions)
        self.assertTrue(instructions.endswith(chat_privacy.DRAFT + addressing.GUIDANCE))
        self.assertIn(initial_read._BLIND, json.loads(second.args[0])["instructions"])
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_staff_request_with_quote_inputs_is_final(self):
        self.http.return_value = response(answer("handoff", []))
        result = self.send(command("message", text="Два взрослых, пусть цену назовёт менеджер лично"))
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.http.call_count, 1)
        self.assertFalse(Case.objects.get().fields)
        self.assertFalse(Offer.objects.exists())

    def test_expired_offer_is_not_a_live_draft(self):
        self.start()
        self.now.return_value += timedelta(minutes=5)
        self.http.return_value = response(answer("handoff", []))
        self.send(command("message", text="Подключите менеджера"))
        self.assertNotIn("draft_quote", wire(self.http.call_args))

    def test_verifier_rejects_transaction_or_hypothesis(self):
        self.start()
        before = Case.objects.get().fields
        self.http.side_effect = [
            response(answer(changes=[change("check_out", "2027-02-02", "2027-02-02")])),
            response(answer("clarify", []))]
        self.send(command("message", text="А если изменить выезд в оплаченной брони на 2027-02-02?"))
        self.assertEqual(self.http.call_count, 2)
        self.assertEqual(Case.objects.get().fields, before)
        self.assertEqual(Offer.objects.count(), 1)
        self.assertFalse(Operation.objects.exists())

    def test_context_flags_cannot_convey_free_text_or_unrelated_fields(self):
        for args in (dict(draft_quote=1), dict(draft_quote="yes"), dict(recent_guide="size"),
                     dict(quote_intake=1), dict(quote_intake=True, draft_quote=True),
                     dict(recent_guide="other", guides={"size": {"languages": ["en"]}})):
            with self.subTest(args=args), self.assertRaises(ValueError):
                model_transport._request(packet(**args), "synthetic")
