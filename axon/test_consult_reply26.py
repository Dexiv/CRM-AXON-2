"""3.2.1, 3.2.3–5. Signed Instagram replies after a mixed consultation."""
from django.test import TestCase, override_settings

from .test_api import HOTEL, Lab
from .test_channel_cases import ChannelCaseSetup
from .test_model_transport import answer, change, response


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ConsultationReplies(ChannelCaseSetup, Lab, TestCase):
    def setUp(self):
        super().setUp()
        config = self.admin.get(HOTEL).json()["config"]
        config["assistant"]["guides"] = {
            "children_ages": {"scope": "Возраст детей", "answers": {"ru": "Возраст указывают в полных годах."}}}
        self.configure(config)

    def consult(self):
        chat = self.receive("guide", "2 взрослых. Как указывать возраст детей?",
                            answer("consult", [change("adults", "2", "2 взрослых")], "children_ages"))
        self.assertEqual(chat.mode, "auto")
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(chat.case.fields["adults"], 2)
        return chat.case

    def answer_latest(self):
        dates = [change("check_in", "2027-02-14", "2027-02-14"),
                 change("check_out", "2027-02-16", "2027-02-16")]
        self.model.side_effect = [response(answer(changes=dates, ask="rooms")), response(answer(changes=dates))]
        self.receive("dates", "2027-02-14 / 2027-02-16", answer(changes=dates))
        self.model.side_effect = None
        self.deliver("rooms")
        chat = self.receive("choice", "Twin", answer(changes=[change("category", "Twin", "Twin")]))
        self.assertEqual(chat.case.focus["question"]["key"], "adults")
        original, = chat.case.focus["open_questions"]
        self.assertEqual(original["key"], "rooms")
        self.deliver("adults")
        case = self.consult()
        self.assertNotIn("question", case.focus)
        self.assertEqual(case.focus["open_questions"], [dict(original, revision=case.revision)])
        self.deliver("advice")
        return original

    def test_only_explicit_quote_resumes_the_older_unanswered_question(self):
        self.answer_latest()
        chat = self.receive("reply", "1", answer(changes=[change("rooms", "1", "1")]),
                            reply_to={"mid": "rooms"})
        self.assertEqual(self.packet()["asked"], ["rooms"])
        self.assertEqual(chat.mode, "auto")
        self.assertEqual(chat.case.fields["rooms"], 1)
        self.assertEqual(chat.case.fields["adults"], 2)

    def test_unquoted_number_does_not_activate_old_question(self):
        self.answer_latest()
        chat = self.receive("bare", "1", answer("clarify", [], "rooms"))
        self.assertEqual(self.packet()["asked"], [])
        self.assertNotIn("rooms", chat.case.fields)

    def test_exact_expiry_is_measured_from_the_original_question(self):
        original = self.answer_latest()
        delay = original["at"] + 900 - int(self.now.return_value.timestamp())
        chat = self.receive("expired", "1", delay=delay, reply_to={"mid": "rooms"})
        self.assertEqual(chat.mode, "waiting")
        self.assertNotIn("rooms", chat.case.fields)

    def test_delivered_calendar_question_outlives_an_unsent_copy(self):
        self.begin()
        chat = self.receive("room", "1 номер", answer(changes=[change("rooms", "1", "1 номер")]))
        current = chat.case.focus["question"]
        self.assertEqual(current["previous_question"], self.primary.focus["question"]["event"])
        case = self.consult()
        self.assertEqual(case.focus["question"], dict(current, revision=case.revision))
        chat = self.receive("year", "2027", answer(changes=[
            change("check_in", "2027-01-14", "2027"), change("check_out", "2027-01-16", "2027")]),
            reply_to={"mid": "first"})
        self.assertEqual(self.packet()["asked"], ["check_in"])
        self.assertEqual(self.packet()["clarification"]["text"], "С 14 по 16 января")
        self.assertEqual(chat.case.fields, dict(rooms=1, adults=2, check_in="2027-01-14", check_out="2027-01-16"))

    def test_an_undelivered_prompt_never_becomes_active(self):
        self.begin(deliver=False)
        chat = self.receive("room", "1 номер", answer(changes=[change("rooms", "1", "1 номер")]))
        self.assertNotIn("previous_question", chat.case.focus["question"])
        case = self.consult()
        self.assertNotIn("question", case.focus)
        self.assertNotIn("open_questions", case.focus)
