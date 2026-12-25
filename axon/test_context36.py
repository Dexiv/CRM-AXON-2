"""3.2.1–6. Post-submission context and evidence, with scripted HTTP responses."""
import json
import os
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .core.limits import MESSAGE_CHARS
from .models import Aftercare, Audit, Case, Operation
from .test_api import Lab, accept, command
from .test_changes34 import LESSON, STAY
from .test_guard35 import read
from .test_model_transport import change


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class PostSubmissionContext(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))

    def submit(self, *, sport=False, two=False):
        if sport:
            self.open("sport")
        self.first = self.send(accept(self.issue(LESSON if sport else STAY)))["case_id"]
        if two:
            self.second = self.send(command("new_case"))["case_id"]
            fields = (dict(kind="membership", service="yoga", participants=3) if sport else
                      STAY | dict(check_in="2027-03-10", check_out="2027-03-13"))
            offer = self.send(command("quote", case_id=self.second, fields=fields))["offer"]
            self.send(accept(offer) | {"case_id": self.second})
        self.model.assert_not_called()
        self.before = self.snapshot()

    @staticmethod
    def snapshot():
        return (list(Case.objects.order_by("pk").values("pk", "stage", "revision", "fields")),
                list(Operation.objects.order_by("pk").values()), list(Aftercare.objects.values()))

    def message(self, text, *responses, intent="clarify", **scope):
        self.model.reset_mock()
        self.model.side_effect = list(responses) if len(responses) > 1 else None
        self.model.return_value = responses[0] if responses else read("clarify")
        result = self.send(command("message", text=text, **scope))
        self.assertEqual((result["mode"], result["intent"]), ("auto", intent))
        self.assertEqual(self.snapshot(), self.before)
        self.assertLessEqual(self.model.call_count, 3)
        if intent == "clarify":
            self.assertIsNone(result["proposal"])
        else:
            self.assertEqual(self.model.call_count, 2)
        return result["proposal"]

    def check_packets(self, previous, selected=None):
        self.assertTrue(self.model.called)
        for call in self.model.call_args_list:
            packet = json.loads(json.loads(call.args[0])["input"])
            self.assertEqual(packet["previous"], previous)
            self.assertEqual(packet["selected"], selected)

    def test_disagreement_preserves_words_but_neither_suggested_target(self):
        self.submit(two=True)
        text = "Отмените одну из моих поездок."
        self.message(text, read("cancel", 1), read("cancel", 2))
        proposal = self.message("№2", read("cancel", 2), intent="cancel")
        self.check_packets(text)
        self.assertEqual(proposal["case_id"], self.second)

    def test_invalid_readings_preserve_the_customer_selected_case(self):
        self.submit(sport=True, two=True)
        text = "Please cancel my membership."
        self.message(text, read("cancel", 1), case_id=self.second)
        proposal = self.message("Вторую", read("cancel", 2), intent="cancel")
        self.check_packets(text, selected=2)
        self.assertEqual(proposal["case_id"], self.second)

    def test_disagreement_does_not_follow_an_explicit_case_switch(self):
        self.submit(two=True)
        self.message("Отмените поездку", read("cancel", 1), read("keep"), case_id=self.first)
        self.message("А здесь?", case_id=self.second)
        self.check_packets(None, selected=2)

    def test_invalid_reading_expires_at_five_minutes(self):
        self.submit()
        self.message("Перенесите выезд", read("change", 1, [change("check_out", "2027-03-10", "?")]))
        self.now.return_value += timedelta(minutes=5)
        self.message("На день")
        self.check_packets(None)

    def test_phone_split_across_turns_is_blocked_and_not_reused(self):
        self.submit()
        self.message("Свяжитесь со мной +996000")
        self.check_packets(None)
        self.message("000000")
        self.model.assert_not_called()
        latest = Audit.objects.filter(topic="intent.read").get(payload__reason="private_input")
        self.assertEqual(latest.payload["calls"], 0)
        self.message("Про поездку")
        self.check_packets(None)

    def test_two_full_length_unicode_messages_survive_short_answer(self):
        self.submit(two=True)
        first, second = "Б" * MESSAGE_CHARS, "界" * MESSAGE_CHARS
        self.message(first)
        self.message(second)
        self.check_packets(first)
        self.message("№2")
        self.check_packets(first + "\n" + second)

    def test_matching_reads_cannot_replace_an_explicit_nonexistent_number(self):
        self.submit(two=True)
        self.message("Отмените заявку №9", read("cancel", 1))
        self.assertIsNone(self.guest.get(self.path).json()["proposal"])

    def test_two_numbers_with_an_exception_can_still_identify_one_request(self):
        self.submit(two=True)
        proposal = self.message("№1 оставьте, отмените №2.", read("cancel", 2), intent="cancel")
        self.assertEqual(proposal["case_id"], self.second)

    def test_matching_reads_cannot_replace_a_literal_participant_count(self):
        self.submit(sport=True)
        text = "Нас будет 3"
        self.message(text, read("change", 1, [change("participants", "4", "3")]))
        proposal = self.message(text, read("change", 1, [change("participants", "3", "3")]),
                                intent="change")
        self.assertEqual(proposal["fields"], {"participants": 3})
