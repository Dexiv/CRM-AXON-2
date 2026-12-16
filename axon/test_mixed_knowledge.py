"""3.2.1, 3.2.3–6. A published answer and a verified update in one turn."""
from datetime import timedelta
import os
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from . import test_prompt_flow as flow
from .channels.worker import deliver_one
from .core import openai_provider
from .knowledge import mixed_answer
from .models import Audit, Case, ChannelDelivery, Conversation, Message, Operation, Submission
from .test_api import BASE, Lab, NOW, STAY, command
from .test_instructions import example
from .test_knowledge import ENTRY, Editor
from .test_message_groups import GroupSetup
from .test_model_transport import answer, change


class MixedClauses(SimpleTestCase):
    def test_one_lookup_for_a_whole_question_between_field_quotes(self):
        chat = object()
        text = "Худи, Синий. Где вход? Самовывоз"
        spans = {"color": [6, 11], "item": (0, 4), "fulfillment": (23, len(text))}
        with patch("axon.knowledge.lookup") as lookup:
            self.assertIs(mixed_answer(chat, text, spans), lookup.return_value)
            lookup.assert_called_once_with(chat, "Где вход")

    def test_malformed_or_unaccounted_input_is_not_an_independent_question(self):
        for text, spans in [
            ("Где вход?", {}), ("Худи. Где вход?", None),
            ("Худи. Где вход?", {"a": [False, 4]}),
            ("Худи. Где вход?", {"a": [0, 99]}),
            ("Худи. Где вход?", {"a": [0, 4], "b": [2, 4]}),
            ("Где Худи вход?", {"a": [4, 8]}),
            ("Худи Где вход?", {"a": [0, 4]}),
            ("Худи? Где вход?", {"a": [0, 4]}),
            ("Худи. Где вход? Как добраться?", {"a": [0, 4]}),
            ("Худи. Где вход? Свободно?", {"a": [0, 4]}),
            ("Худи, если свободно. Где вход?", {"a": [0, 4]}),
            ("Худи. Скидка. Где вход?", {"a": [0, 12]}),
            ("Худи. Где вход? " + " " * 8000, {"a": [0, 4]}),
            ("Худи. Где " + "я" * 240, {"a": [0, 4]}),
        ]:
            with self.subTest(text=text[:60], spans=spans), patch("axon.knowledge.lookup") as lookup:
                self.assertIsNone(mixed_answer(None, text, spans))
                lookup.assert_not_called()


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class MixedWeb(Editor, Lab, TestCase):
    install = flow.PromptRoute.install
    packet = flow.PromptRoute.packet

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "synthetic-only"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))
        self.publish_faq()

    def test_hotel_one_reply_and_one_audit_even_on_replay(self):
        self.transport.return_value = flow.proposal(("adults", "2", "2 взрослых"))
        request = command("message", text="2 взрослых. Где вход?")
        result = self.send(request)
        self.assertTrue(self.send(request)["duplicate"])
        self.assertEqual(self.transport.call_count, 2)
        self.assertEqual(Case.objects.get().fields, {"adults": 2})
        self.assertEqual(Message.objects.get(author="assistant").body, result["reply"])
        self.assertTrue(result["reply"].startswith(ENTRY["answer"] + "\n"))
        self.assertNotIn(ENTRY["source"], str(result))
        self.assertNotIn(ENTRY["answer"], str(self.packet()))
        trace = Audit.objects.get(topic="case.command").payload
        self.assertTrue(trace["mixed_knowledge"])
        self.assertEqual(trace["knowledge"]["key"], ENTRY["key"])
        self.assertEqual(trace["asked"], Case.objects.get().focus["question"]["key"])
        self.assertFalse(Operation.objects.exists())

    def test_general_profile_question_first_preserves_next_field(self):
        self.install("apparel")
        self.publish_faq(url=BASE + "/profiles/apparel/knowledge")
        self.transport.return_value = flow.proposal(("item", "Худи", "Худи"), ask="size")
        result = self.ask("ГДЕ   вход? Худи")
        self.assertEqual(result["fields"], {"item": "Худи"})
        question = example("apparel")["assistant"]["questions"]["size"]
        self.assertEqual(result["reply"], ENTRY["answer"] + "\n" + question)
        self.transport.return_value = flow.proposal(("size", "M", "M"))
        self.assertEqual(self.ask("M")["fields"], {"item": "Худи", "size": "M"})
        self.assertEqual(self.packet()["asked"], ["size"])
        self.assertFalse(Submission.objects.exists())

    def test_approved_detour_preserves_pending_period_without_replaying_the_faq(self):
        self.transport.return_value = flow.proposal(intent="clarify", ask="check_in")
        self.ask("С 14 по 16 января")
        self.transport.return_value = flow.proposal(("adults", "2", "2 взрослых"))
        result = self.ask("2 взрослых. Где вход?")
        self.assertTrue(result["reply"].startswith(ENTRY["answer"] + "\n"))
        self.transport.reset_mock()
        self.transport.return_value = flow.proposal(("check_in", "2027-01-14", "2027"),
                                                    ("check_out", "2027-01-16", "2027"))
        self.ask("2027")
        self.assertEqual(self.packet(0)["clarification"]["text"], "С 14 по 16 января")
        self.assertEqual(Case.objects.get().fields, {"adults": 2, "check_in": "2027-01-14",
                                                   "check_out": "2027-01-16"})

    def test_unpublished_other_profile_expiry_and_partial_matches(self):
        hotel = Conversation.objects.get()
        self.open("sport")
        sport = Conversation.objects.exclude(pk=hotel.pk).get()
        text = "2 взрослых. Где вход?"
        spans = {"adults": [0, 10]}
        self.assertIsNone(mixed_answer(sport, "2 участника. Где вход?", {"participants": [0, 11]}))
        for question in ("Где вход в зал?", "Где вход и цена?", "Где вход\u200b?"):
            self.assertIsNone(mixed_answer(hotel, "2 взрослых. " + question, spans))
        self.now.return_value = NOW + timedelta(days=2)
        self.assertIsNone(mixed_answer(hotel, text, spans))
        self.now.return_value = NOW
        self.publish_faq([], revision=1)
        self.assertIsNone(mixed_answer(hotel, text, spans))

    def test_sport_supplies_its_own_answer_to_the_same_question(self):
        self.open("sport")
        sport_answer = "Вход со двора."
        self.publish_faq([ENTRY | {"answer": sport_answer}], url=BASE + "/profiles/sport/knowledge")
        self.transport.return_value = flow.proposal(("participants", "2", "2 участника"))
        result = self.ask("Где вход? 2 участника")
        self.assertTrue(result["reply"].startswith(sport_answer + "\n"))
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"participants": 2})
        self.assertNotIn(ENTRY["answer"], result["reply"])

    def test_price_is_not_prefixed_by_faq_and_does_not_submit(self):
        self.send(command("quote", fields={k: v for k, v in STAY.items() if k != "rooms"}))
        self.transport.return_value = flow.proposal(("rooms", "1", "1 номер"))
        result = self.ask("1 номер. Где вход?")
        self.assertEqual(result["offer"]["total"], "20000.00")
        self.assertNotIn(ENTRY["answer"], result["reply"])
        self.assertNotIn("knowledge", result)
        self.assertFalse(Operation.objects.exists())

    def test_failed_independent_reading_wins_over_faq(self):
        self.transport.side_effect = [flow.proposal(("adults", "2", "2 взрослых")),
                                      flow.proposal(intent="clarify")]
        result = self.ask("2 взрослых. Где вход?")
        self.assertEqual(result["mode"], "waiting")
        self.assertNotIn("reply", result)
        self.assertFalse(Case.objects.get().fields)
        self.assertFalse(Audit.objects.filter(payload__mixed_knowledge=True).exists())


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class MixedInstagram(Editor, GroupSetup, Lab, TestCase):
    def combined_turn(self):
        self.publish_faq()
        self.part("fact", "2 взрослых")
        self.part("question", "Где вход?", delay=1)
        self.interpret(answer(changes=[change("adults", "2", "2 взрослых")]))
        row = ChannelDelivery.objects.get()
        self.assertTrue(row.message.body.startswith(ENTRY["answer"] + "\n"))
        self.assertEqual(row.conversation.case.fields, {"adults": 2})
        return row

    def test_group_reconstructed_before_delivery(self):
        row = self.combined_turn()
        self.deliver("question-sent")
        self.assertEqual(self.sender.call_args.kwargs["text"], row.message.body)

    def test_republication_cancels_combined_delivery(self):
        row = self.combined_turn()
        self.publish_faq([ENTRY | {"answer": "Вход справа."}], revision=1)
        self.assertTrue(deliver_one(self.org.slug, self.channel.pk))
        row.refresh_from_db()
        self.assertEqual(row.state, "cancelled")
        self.sender.assert_not_called()
