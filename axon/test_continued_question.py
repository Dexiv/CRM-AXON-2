"""3.1.2, 3.2.1, 3.2.3. A hotel period and its delivery evidence have separate lifetimes."""
from datetime import timedelta

from django.test import TestCase, override_settings

from .channels.worker import deliver_one
from .models import ChannelDelivery, Message
from .test_api import Lab
from .test_channel_cases import ChannelCaseSetup
from .test_model_transport import answer, change


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ContinuedQuestion(ChannelCaseSetup, Lab, TestCase):
    period = "С 14 по 16 января"
    dates = {"check_in": "2027-01-14", "check_out": "2027-01-16"}

    def adults(self, text="2 взрослых", **metadata):
        return self.receive("b", text, answer(changes=[change("adults", "2", "2 взрослых")]), **metadata)

    def year(self, **metadata):
        return self.receive("year", "2027", answer(changes=[
            change(key, value, "2027") for key, value in self.dates.items()]), **metadata)

    def completed(self, chat, fields):
        self.assertEqual(chat.mode, "auto")
        self.assertEqual(self.packet()["asked"], ["check_in"])
        self.assertEqual(self.packet()["clarification"], {"asked": "check_in", "text": self.period})
        self.assertEqual(self.packet()["facts"], fields)
        self.assertEqual(chat.case.fields, {**fields, **self.dates})
        self.assertEqual(self.model.call_count, 2)

    def cancel_obsolete(self):
        count = self.sender.call_count
        self.assertTrue(deliver_one("lab", self.channel.pk))
        self.assertEqual(self.sender.call_count, count)

    def test_delivered_question_survives_two_unsent_replacements_and_only_next_need_is_sent(self):
        self.begin()
        self.adults()
        self.receive("c", "1 номер", answer(changes=[change("rooms", "1", "1 номер")]))
        chat = self.year()
        self.completed(chat, {"adults": 2, "rooms": 1})
        self.assertEqual(list(Message.objects.filter(conversation=chat, author="client")
                              .order_by("seq").values_list("body", flat=True)),
                         [self.period, "2 взрослых", "1 номер", "2027"])
        self.cancel_obsolete()
        self.cancel_obsolete()
        row = self.deliver("next")
        self.assertEqual(chat.case.focus["question"]["key"], "children_ages")
        self.assertEqual(row.message.event_id, chat.case.focus["question"]["event"] + "/assistant")
        self.assertEqual(self.sender.call_count, 2)
        self.assertFalse(deliver_one("lab", self.channel.pk))

    def test_quoted_original_question_still_selects_its_own_stay(self):
        self.split()
        self.adults(reply_to={"mid": "first"})
        chat = self.year(reply_to={"mid": "first"})
        self.assertEqual(chat.mode, "auto")
        self.assertEqual(self.packet()["clarification"]["text"], self.period)
        self.primary.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual(self.primary.fields, {"adults": 2, **self.dates})
        self.assertEqual((self.second.fields, self.second.focus, self.second.revision), ({}, {}, 0))

    def test_explicit_correction_replaces_the_party_size_without_changing_the_period(self):
        self.begin()
        self.adults()
        correction = "Поправка, 3 взрослых"
        self.receive("c", correction, answer(changes=[change("adults", "3", correction)]))
        self.assertEqual(self.packet()["facts"], {"adults": 2})
        self.assertEqual(self.model.call_count, 2)
        self.completed(self.year(), {"adults": 3})

    def test_unaccounted_text_breaks_the_link_even_when_a_fact_was_extracted(self):
        self.begin()
        self.adults("2 взрослых, даты ещё изменим")
        chat = self.receive("year", "2027", reply_to={"mid": "first"})
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, {"adults": 2})

    def test_only_replacement_delivered_still_uses_the_original_period(self):
        self.begin(deliver=False)
        self.adults()
        self.assertEqual(self.packet()["asked"], [])
        self.assertNotIn("clarification", self.packet())
        self.cancel_obsolete()
        self.deliver("replacement")
        self.completed(self.year(reply_to={"mid": "replacement"}), {"adults": 2})

    def test_no_delivery_does_not_allow_a_year_after_intervening_facts(self):
        self.begin(deliver=False)
        self.adults()
        chat = self.year()
        self.assertEqual(self.packet()["asked"], [])
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(chat.case.fields, {"adults": 2})
        self.assertEqual(chat.mode, "waiting")
        self.sender.assert_not_called()

    def test_original_period_expires_even_when_replacement_was_just_queued(self):
        self.begin()
        self.now.return_value += timedelta(seconds=893)  # delivery + fact + year add seven seconds
        self.adults()
        chat = self.year()
        self.assertEqual(self.packet()["asked"], [])
        self.assertNotIn("clarification", self.packet())
        self.assertEqual(chat.case.fields, {"adults": 2})
        self.assertEqual(chat.mode, "waiting")

    def test_new_period_cannot_borrow_the_january_receipt(self):
        self.begin()
        self.adults("2 взрослых, перенос на 15.02–17.02")
        chat = self.receive("year", "2027", reply_to={"mid": "first"})
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, {"adults": 2})

    def test_changed_story_disables_the_continuation(self):
        self.begin()
        self.adults()
        self.source("300", "Новая публикация")
        chat = self.receive("year", "2027", reply_to={"mid": "first"})
        self.assertEqual(chat.mode, "waiting")
        self.assertEqual(chat.case.fields, {"adults": 2})
        self.assertEqual(ChannelDelivery.objects.filter(state="sent").count(), 1)
