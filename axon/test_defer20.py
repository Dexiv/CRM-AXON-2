"""3.2.1, 3.2.3–5. A receipt for another fact is not a second question."""
from datetime import timedelta
import os
from unittest.mock import patch

from django.test import Client, TestCase, override_settings

from . import test_prompt_channel as channel, test_prompt_flow as flow
from .channels import transport
from .core import openai_provider
from .models import Audit, Case, ChannelDelivery, Message, Offer, Operation, Submission
from .test_api import BASE, Lab, command
from .test_instructions import example
from .test_knowledge import Editor, ENTRY
from .test_model_transport import answer, change


RECEIPT = "Спасибо, учту. Остальные детали можно прислать, когда будет удобно."
ITEM = ("item", "Худи", "Худи")
SIZE = ("size", "M", "M")
COLOR = ("color", "Синий", "Синий")
PICKUP = ("fulfillment", "Самовывоз", "Самовывоз")


@override_settings(LOCAL=True, AXON_SIMULATOR=False, AXON_FIXTURES=True)
class DeferredQuestions(Editor, Lab, TestCase):
    install = flow.PromptRoute.install
    packet = flow.PromptRoute.packet

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "synthetic-only"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def case(self):
        return Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])

    def last_assistant(self):
        return Message.objects.filter(conversation_id=self.case().conversation_id,
                                      author="assistant").latest("seq")

    def start(self):
        self.install("apparel")
        self.transport.return_value = flow.proposal(ITEM, SIZE, COLOR)
        result = self.ask("Худи M Синий")
        self.assertEqual(result["missing"], ["quantity"])
        self.assertEqual(result["reply"], example("apparel")["assistant"]["questions"]["quantity"])
        return self.last_assistant().seq

    def add_pickup(self, ask="quantity"):
        self.transport.return_value = flow.proposal(PICKUP, ask=ask)
        event = command("message", text="Самовывоз")
        result = self.send(event)
        self.assertEqual(result["reply"], RECEIPT)
        self.assertEqual(self.last_assistant().body, RECEIPT)
        self.assertEqual(result["missing"], ["quantity"])
        self.assertEqual(result["fields"]["fulfillment"], "Самовывоз")
        return event

    def reject(self, seq):
        before = self.case()
        self.transport.reset_mock()
        self.assertEqual(self.send(command("message", text="2", reply_to_seq=seq), 409)["error"],
                         "stale_question")
        self.transport.assert_not_called()
        self.assertEqual(self.case().fields, before.fields)
        self.assertEqual(self.case().focus, before.focus)

    def test_old_quote_remains_valid_but_receipt_is_not_a_question(self):
        seq = self.start()
        original = self.case().focus["question"]
        self.now.return_value += timedelta(seconds=60)
        event = self.add_pickup()
        case = self.case()
        current = case.focus["question"]
        self.assertIs(current["deferred"], True)
        self.assertEqual(current["revision"], case.revision)
        self.assertGreater(case.revision, original["revision"])
        for key in ("key", "at", "event", "source"):
            self.assertEqual(current[key], original[key])
        audit = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual(audit["deferred_question"], "quantity")
        self.assertEqual(audit["deferred_event"], original["event"])
        self.assertNotIn("asked", audit)
        self.assertNotIn("clarification", current)
        receipt = self.last_assistant().seq
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.last_assistant().seq, receipt)
        self.reject(receipt)
        self.transport.return_value = flow.proposal(("quantity", "2", "2"))
        result = self.send(command("message", text="2", reply_to_seq=seq))
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(result["fields"], {**case.fields, "quantity": 2})
        self.assertEqual(result["stage"], "review")
        self.assertFalse(Submission.objects.exists())
        self.reject(seq)

    def test_short_unquoted_reply_after_server_selected_question(self):
        self.start()
        self.add_pickup(ask="")
        self.transport.return_value = flow.proposal(("quantity", "3", "3"))
        result = self.ask("3")
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertEqual(self.packet()["facts"]["fulfillment"], "Самовывоз")
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(result["fields"]["quantity"], 3)

    def test_second_addition_cannot_defer_the_same_question_twice(self):
        self.install("apparel")
        self.transport.return_value = flow.proposal(ITEM, SIZE, ask="quantity")
        self.ask("Худи M")
        self.transport.return_value = flow.proposal(COLOR, ask="quantity")
        self.assertEqual(self.ask("Синий")["reply"], RECEIPT)
        self.transport.return_value = flow.proposal(PICKUP, ask="quantity")
        result = self.ask("Самовывоз")
        self.assertEqual(result["missing"], ["quantity"])
        self.assertEqual(result["reply"], example("apparel")["assistant"]["questions"]["quantity"])
        self.assertNotIn("deferred", self.case().focus["question"])

    def test_receipt_never_refreshes_the_original_deadline(self):
        seq = self.start()
        self.now.return_value += timedelta(seconds=899)
        self.add_pickup()
        self.now.return_value += timedelta(seconds=1)
        self.reject(seq)

    def test_expired_prompt_requires_a_fresh_question(self):
        seq = self.start()
        self.now.return_value += timedelta(seconds=900)
        self.transport.return_value = flow.proposal(PICKUP)
        result = self.ask("Самовывоз")
        self.assertEqual(self.packet()["asked"], [])
        self.assertEqual(result["reply"], example("apparel")["assistant"]["questions"]["quantity"])
        self.reject(seq)

    def test_replacement_with_addition_revokes_the_old_question(self):
        seq = self.start()
        replace = ("size", "L", "L")
        self.transport.side_effect = [flow.proposal(replace, PICKUP), flow.proposal(replace)]
        result = self.ask("L, Самовывоз")
        self.assertEqual(result["fields"]["size"], "L")
        self.assertEqual(result["reply"], example("apparel")["assistant"]["questions"]["quantity"])
        self.reject(seq)

    def test_different_missing_field_gets_its_own_question(self):
        self.start()
        self.transport.return_value = flow.proposal(("quantity", "2", "2"))
        result = self.ask("2")
        self.assertEqual(result["missing"], ["fulfillment"])
        self.assertEqual(result["reply"], example("apparel")["assistant"]["questions"]["fulfillment"])
        self.assertNotIn("deferred", self.case().focus["question"])

    def test_mixed_knowledge_reply_keeps_the_answer_and_question(self):
        self.start()
        self.publish_faq(url=BASE + "/profiles/apparel/knowledge")
        self.transport.return_value = flow.proposal(PICKUP, ask="quantity")
        result = self.ask("Самовывоз. Где вход?")
        question = example("apparel")["assistant"]["questions"]["quantity"]
        self.assertEqual(result["reply"], ENTRY["answer"] + "\n" + question)
        self.assertNotIn("deferred", self.case().focus["question"])

    def test_new_ambiguity_keeps_its_own_source(self):
        self.start()
        self.transport.return_value = flow.proposal(PICKUP, ask="quantity")
        text = "Самовывоз, а по количеству две или три?"
        result = self.ask(text)
        self.assertNotEqual(result["reply"], RECEIPT)
        self.assertTrue(self.case().focus["question"]["clarification"])
        self.transport.return_value = flow.proposal(("quantity", "3", "три"))
        self.ask("три")
        self.assertEqual(self.packet()["clarification"]["text"], text)

    def test_dispute_precedes_a_configured_group_once_without_writing_either_value(self):
        from .test_collection_stages import DATES, PARTY
        from .test_api import HOTEL
        config = self.admin.get(HOTEL).json()["config"]
        config["assistant"]["collection_steps"] = [DATES, PARTY]
        self.configure(config)
        self.open()
        first = flow.proposal(("adults", "2", "Двое взрослых"))
        second = flow.proposal(("adults", "3", "Двое взрослых"))
        self.transport.side_effect = [first, second, first, second]
        result = self.ask("Двое взрослых")
        self.assertEqual(result["reply"], config["assistant"]["questions"]["adults"])
        self.assertEqual(self.case().fields, {})
        self.assertEqual(self.ask("Двое взрослых")["mode"], "waiting")
        self.assertEqual(self.case().fields, {})
        self.assertFalse(Offer.objects.exists())

    def test_hotel_date_prompt_is_not_silenced_by_a_category(self):
        self.transport.return_value = flow.proposal(
            ("check_in", "2027-06-15", "2027-06-15"), ("rooms", "1", "один номер"),
            ("adults", "2", "двое взрослых"), ("children_ages", "none", "без детей"))
        first = self.ask("Заезд 2027-06-15, один номер, двое взрослых, без детей")
        self.assertEqual(first["missing"], ["check_out"])
        self.transport.return_value = flow.proposal(("category", "Twin", "Twin"))
        second = self.ask("Twin")
        self.assertEqual(second["reply"], first["reply"])
        self.assertEqual(self.case().fields["category"], "Twin")
        self.assertNotIn("deferred", self.case().focus["question"])
        self.assertFalse(Offer.objects.exists())

    def test_sport_waits_for_service_before_issuing_a_quote(self):
        self.open("sport")
        self.transport.return_value = flow.proposal(("kind", "membership", "Абонемент"))
        self.ask("Абонемент")
        self.assertEqual(self.case().focus["question"]["key"], "service")
        participants = ("participants", "2", "Два участника")
        self.transport.side_effect = [flow.proposal(participants, ask="service"), flow.proposal(participants)]
        result = self.ask("Два участника")
        self.assertEqual(result["missing"], ["service"])
        self.assertEqual(result["reply"], RECEIPT)
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())
        self.transport.side_effect = None
        self.transport.return_value = flow.proposal(("service", "yoga", "Йога"))
        result = self.ask("Йога")
        self.assertEqual(self.packet(-2)["asked"], ["service"])
        self.assertEqual(result["offer"]["total"], "6000.00")
        self.assertTrue(result["offer"]["simulation"])
        self.assertFalse(Operation.objects.exists())


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DeferredDelivery(Lab, TestCase):
    connect = channel.PromptChannel.connect
    incoming = channel.PromptChannel.incoming
    deliver = channel.PromptChannel.deliver
    packet = channel.PromptChannel.packet

    def setUp(self):
        super().setUp()
        self.external = Client(enforce_csrf_checks=True)
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.sender = self.enterContext(patch.object(transport, "send", side_effect=["301", "302", "303"]))
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_API_KEY": "synthetic-only", "AXON_OPENAI_MODEL": "synthetic-model"}))
        self.sequence = 0
        self.connect("apparel")
        self.incoming("Худи M Синий", answer(changes=[change(*value) for value in (ITEM, SIZE, COLOR)]))

    def test_delivered_question_stays_bound_to_original_external_id(self):
        self.deliver()
        self.incoming("Самовывоз", answer(changes=[change(*PICKUP)], ask="quantity"))
        self.assertEqual(ChannelDelivery.objects.get(state="queued").message.body, RECEIPT)
        self.deliver()
        case = self.incoming("3", answer(changes=[change("quantity", "3", "3")]), reply=301)
        self.assertEqual(self.packet()["asked"], ["quantity"])
        self.assertEqual(case.fields["quantity"], 3)
        self.assertFalse(Submission.objects.exists())

    def test_queued_question_must_not_be_replaced_by_an_acknowledgement(self):
        self.incoming("Самовывоз", answer(changes=[change(*PICKUP)], ask="quantity"))
        self.assertEqual(self.packet()["asked"], [])
        self.assertEqual(ChannelDelivery.objects.filter(state="queued").latest("message__seq").message.body,
                         example("apparel")["assistant"]["questions"]["quantity"])
