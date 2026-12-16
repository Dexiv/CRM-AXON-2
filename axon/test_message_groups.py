"""3.2.1–5. Real model validation, synthetic replies. No live accounts or language service."""
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings

from .channels.context import reply
from .channels.worker import process_one
from .core import reasoning
from .models import Audit, ChannelDelivery, ChannelInput, Message
from .test_api import Lab, post
from .test_channel_cases import ChannelCaseSetup
from .test_channels import ig
from .test_model_transport import answer, change, response
from .test_reasoning import request, update


class FragmentEvidence(SimpleTestCase):
    def test_number_is_checked_at_start_of_next_line(self):
        proposal = update(change("count", "2", "2 участника"))
        packet = request("Здравствуйте\n2 участника")
        self.assertEqual(reasoning.checked(packet, proposal, 1).patch, {"count": 2})
        for text in ("Всего 12 участника", "Цена 1,2 участника", "5-2 участника"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "partial_number"):
                reasoning.checked(request(text), proposal, 1)

    def test_isolated_number_does_not_borrow_a_label_from_adjacent_line(self):
        for text, evidence in (("Здравствуйте\n2", "2"), ("2\nПривет", "2\nПривет"), ("2\n3", "3")):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "unbound_number"):
                reasoning.checked(request(text), update(change("count", evidence[0], evidence)), 1)
        packet = request("Здравствуйте\n2", asked=["count"])
        self.assertEqual(reasoning.checked(packet, update(change("count", "2", "2")), 1).patch, {"count": 2})
        with self.assertRaisesRegex(ValueError, "unbound_number"):
            reasoning.checked(request("2\n3", asked=["count"]), update(change("count", "3", "3")), 1)

    def test_list_field_needs_its_own_question_for_an_isolated_number(self):
        packet = request("Привет\n2")
        packet["fields"][-1]["integer_list"] = {"min": 1, "max": 9, "max_items": 3}
        with self.assertRaisesRegex(ValueError, "unbound_number"):
            reasoning.checked(packet, update(change("note", "2", "2")), 1)

    def test_boolean_on_its_own_line_still_needs_verification(self):
        proposed = [change("wrap", "true", "Да")]
        self.assertEqual(reasoning.uncertain_changes(request("Заказ\nДа"), proposed, False), proposed)


class GroupSetup(ChannelCaseSetup):
    def setUp(self):
        super().setUp()
        result = post(self.admin, self.url, {"enabled": True, "collect_seconds": 3})
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json()["collect_seconds"], 3)

    def part(self, key, text, delay=0, back=0, **meta):
        self.now.return_value += timedelta(seconds=delay)
        payload = ig(key, text, None)
        event = payload["entry"][0]["messaging"][0]
        event["timestamp"] = int(self.now.return_value.timestamp() - back) * 1000
        event["message"].update(meta)
        self.emit(payload)
        return ChannelInput.objects.get(channel=self.channel, external_id=key)

    def interpret(self, prediction, delay=3):
        self.now.return_value += timedelta(seconds=delay)
        self.model.reset_mock()
        self.model.side_effect = None
        self.model.return_value = response(prediction)
        if prediction["ask"] and prediction["changes"]:
            self.model.side_effect = [response(prediction), response({**prediction, "ask": ""})]
        self.process()
        return self.packet()


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class MessageGroups(GroupSetup, Lab, TestCase):
    def test_window_is_bounded_integer_and_admin_only(self):
        for value in (-1, 6, 3.0, True, None, "3", {}, []):
            self.assertEqual(post(self.admin, self.url, {"enabled": True, "collect_seconds": value}).status_code, 400)
        employee, _ = self.employee("operator")
        self.assertEqual(post(employee, self.url, {"enabled": True, "collect_seconds": 1}).status_code, 403)
        self.assertEqual(post(self.admin, self.url, {"enabled": True}).json()["collect_seconds"], 3)
        self.assertEqual(post(self.admin, self.url, {"enabled": True, "collect_seconds": 0}).status_code, 200)
        self.part("one", "Здравствуйте")
        self.interpret(answer("clarify", [], "check_in"), delay=0)

    def test_hotel_period_and_count_in_same_group_followed_by_year(self):
        first = self.part("first", "С 14 по 16 января")
        second = self.part("second", "2 взрослых", delay=1)
        packet = self.interpret(answer(changes=[change("adults", "2", "2 взрослых")], ask="check_in"))
        self.assertEqual(packet["text"], first.body + "\n" + second.body)
        self.assertEqual(self.model.call_count, 2)  # proposal and independent evidence verification
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(second.group_head_id, first.pk)
        self.assertEqual(first.case.fields, {"adults": 2})
        self.assertEqual(ChannelDelivery.objects.count(), 1)
        trace = Audit.objects.get(topic="case.command", payload__channel_input=str(first.pk))
        self.assertEqual(trace.payload["channel_inputs"], [str(first.pk), str(second.pk)])
        self.deliver("q")
        year = self.part("y", "2027", delay=1)
        dates = {"check_in": "2027-01-14", "check_out": "2027-01-16"}
        packet = self.interpret(answer(changes=[change(k, v, "2027") for k, v in dates.items()]))
        self.assertEqual(packet["asked"], ["check_in"])
        self.assertIn(first.body, packet["clarification"]["text"])
        self.assertNotIn("2 взрослых", packet["clarification"]["text"])
        year.refresh_from_db()
        self.assertEqual(year.case.fields, {"adults": 2, **dates})
        self.assertEqual(Message.objects.filter(author="client").count(), 2)

    def test_replaced_quantity_does_not_become_a_calendar_day(self):
        self.part("one", "2 взрослых")
        self.part("two", "Ой, 3 взрослых")
        self.interpret(answer(changes=[change("adults", "3", "3 взрослых")], ask="check_in"))
        self.deliver("q")
        self.part("y", "2027", delay=1)
        packet = self.interpret(answer("clarify", [], "check_in"))
        self.assertEqual(packet["facts"], {"adults": 3})
        self.assertNotIn("clarification", packet)

    def test_staff_request_with_facts_produces_one_handoff_and_no_draft_response(self):
        first = self.part("body", "Нас двое")
        self.part("staff", "Соедините с человеком")
        packet = self.interpret(answer("handoff", []))
        self.assertEqual(packet["text"], "Нас двое\nСоедините с человеком")
        first.refresh_from_db()
        self.assertEqual(first.thread.conversation.mode, "waiting")
        self.assertEqual(first.case.fields, {})
        self.assertFalse(ChannelDelivery.objects.exists())
        self.assertEqual(self.model.call_count, 1)

    def test_contact_in_a_later_fragment_blocks_the_entire_external_request(self):
        first = self.part("body", "Требуется помощь")
        self.part("contact", "+000 000 000 000")
        self.now.return_value += timedelta(seconds=3)
        self.process()
        self.model.assert_not_called()
        first.refresh_from_db()
        self.assertEqual(first.thread.conversation.mode, "waiting")
        self.assertEqual(ChannelInput.objects.filter(state="done").count(), 2)

    def test_batch_frozen_and_reply_to_a_fragment_uses_same_client_message(self):
        one = self.part("first", "Добрый день")
        two = self.part("second", "Нас двое")
        self.interpret(answer(changes=[change("adults", "2", "двое")]))
        item = self.part("reply", "Про это", reply_to={"mid": "second"})
        self.assertEqual(reply(item).parent.pk, one.pk)
        self.assertEqual(reply(item).message.body, one.body + "\n" + two.body)
        for values in ({"group_head_id": None}, {"arrival": 180}, {"plain_text": False}):
            with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                ChannelInput.objects.filter(pk=two.pk).update(**values)

    def test_pause_and_source_do_not_join_separate_turns(self):
        self.part("one", "Здравствуйте")
        self.part("later", "Другая поездка", delay=4)
        self.part("source", "Что здесь?", reply_to={"story": {"id": "300"}})
        self.assertEqual(self.interpret(answer("clarify", [], "check_in"))["text"], "Здравствуйте")
        self.assertEqual(self.interpret(answer("clarify", [], "check_in"))["text"], "Другая поездка")
        self.assertEqual(ChannelInput.objects.get(external_id="source").state, "queued")

    def test_non_plain_messages_cannot_be_collected(self):
        self.part("one", "Здравствуйте")
        self.part("button", "Выбор", quick_reply={"payload": "opaque"})
        self.part("three", "Дальше")
        self.assertEqual(self.interpret(answer("clarify", [], "check_in"))["text"], "Здравствуйте")
        self.assertFalse(ChannelInput.objects.get(external_id="button").plain_text)

    def test_reverse_provider_timestamp_is_never_spliced_in(self):
        self.part("first", "Две ночи")
        self.part("earlier", "Ещё день", back=4)
        self.assertEqual(self.interpret(answer("clarify", [], "check_in"))["text"], "Две ночи")
        self.model.reset_mock()
        self.process()
        self.model.assert_not_called()
        self.assertEqual(ChannelInput.objects.get(external_id="earlier").thread.conversation.mode, "waiting")

    def test_transport_text_limit_splits_before_2000_without_truncating(self):
        parts = [self.part(str(i), letter * 512) for i, letter in enumerate("abcde")]
        packet = self.interpret(answer("clarify", [], "check_in"))
        self.assertEqual(packet["text"], "\n".join(item.body for item in parts[:3]))
        self.assertEqual(ChannelInput.objects.filter(state="queued").count(), 2)

    def test_sustained_traffic_cannot_starve_the_oldest_turn(self):
        for i in range(7):
            self.part(str(i), f"Часть {i}", delay=2 if i else 0)
        packet = self.interpret(answer("clarify", [], "check_in"), delay=0)
        self.assertEqual(packet["text"].splitlines(), [f"Часть {i}" for i in range(5)])
        self.assertEqual(ChannelInput.objects.filter(state="queued").count(), 2)


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SportsGroups(GroupSetup, Lab, TestCase):
    profile_code = "sport"

    def test_single_turn_without_hotel_fields_or_repeated_questions(self):
        first = self.part("a", "Ходим на йогу")
        self.part("b", "втроём", delay=1)
        packet = self.interpret(answer(changes=[
            change("service", "yoga", "йогу"), change("participants", "3", "втроём")]))
        first.refresh_from_db()
        self.assertEqual(packet["text"], "Ходим на йогу\nвтроём")
        self.assertEqual(first.case.fields, {"service": "yoga", "participants": 3})
        self.assertEqual(ChannelDelivery.objects.count(), 1)
        self.assertFalse(process_one("lab", self.channel.pk))
