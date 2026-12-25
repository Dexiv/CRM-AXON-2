"""§§3.2.1–3.2.6, 3.3.2. A form of address belongs only to the current chat."""
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Case, Conversation, Message, Offer, Operation, RequestReading
from .test_api import Lab, accept, command
from .test_changes34 import LESSON, STAY
from .test_model_transport import answer, response


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class PreferredName49(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="mock"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))

    def name(self):
        return Conversation.objects.get(tenant=self.org, pk=self.path.rsplit("/", 1)[1]).preferred_name

    def business_data(self):
        return (list(Case.objects.order_by("pk").values("pk", "stage", "fields")),
                *[list(table.objects.order_by("pk").values()) for table in (Offer, Operation, Aftercare)])

    def turn(self, text, intent, ask="", *, submitted=False):
        vote = answer(intent, [], ask)
        if submitted:
            vote["voice"] = "ru"
        self.api.reset_mock()
        self.api.return_value = response(vote)
        before = self.business_data()
        event = command("message", text=text)
        self.last_event = event
        result = self.send(event)
        self.assertEqual(result["mode"], "auto")
        self.assertIsNone(result.get("proposal"))
        self.assertEqual(self.api.call_count, 2)
        for call in self.api.call_args_list:
            body = json.loads(call.args[0])
            packet = json.loads(body.pop("input"))
            # The customer's current words can contain a name, including a denial.
            # There must be no stored name in history, facts or instructions.
            self.assertEqual(packet.pop("text"), text)
            for name in ("Даниил", "Айбек"):
                self.assertNotIn(name, str((body, packet)))
        after = self.name(), Message.objects.count(), RequestReading.objects.count()
        replay = self.send(event)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(after, (self.name(), Message.objects.count(), RequestReading.objects.count()))
        self.assertEqual(before, self.business_data())
        if submitted:
            self.assertEqual(replay["reply"], result["reply"])
        return result["reply"]

    def correction(self, *, submitted):
        self.assertIsNone(self.name())
        intro = self.turn("Меня зовут Даниил", "name_ru", "word:3", submitted=submitted)
        introduction = self.last_event
        self.assertIn("Даниил", intro)
        self.assertEqual(self.name(), "Даниил")
        self.assertIn("Даниил", self.turn("Здравствуйте", "greet_ru", submitted=submitted))
        denied = self.turn("Давайте без имени", "forget_ru", submitted=submitted)
        self.assertEqual(denied, "Конечно, буду обращаться к вам без имени.")
        self.assertIsNone(self.name())
        renamed = self.turn("Теперь зовите меня Айбек", "name_ru", "word:4", submitted=submitted)
        self.assertEqual(self.name(), "Айбек")
        for reply in (renamed, self.turn("Здравствуйте", "greet_ru", submitted=submitted)):
            self.assertIn("Айбек", reply)
            self.assertNotIn("Даниил", reply)
        # A delayed retry of the original introduction must not restore the old name.
        self.api.reset_mock()
        late = self.send(introduction)
        self.assertTrue(late["duplicate"])
        self.assertNotIn("Даниил", late.get("reply", ""))
        self.assertEqual(self.name(), "Айбек")
        self.api.assert_not_called()

    def test_correction_in_fresh_chat(self):
        self.correction(submitted=False)

    def test_correction_after_submission_does_not_change_request(self):
        self.send(accept(self.issue(STAY)))
        self.correction(submitted=True)
        total = self.turn("Сколько в заявке?", "consult", "total:1", submitted=True)
        self.assertIn("10 000 KGS", total)
        self.assertNotIn("Айбек", total)
        self.assertNotIn("Даниил", total)

    def test_different_speaker_cannot_recover_a_submitted_total(self):
        self.send(accept(self.issue(STAY)))
        before = self.business_data()
        self.api.return_value = response(dict(answer("switch_ru", []), voice="ru"))
        event = command("message", text="Это не Даниил. Здесь теперь пишу я, что он у вас заказывал?")
        result = self.send(event)
        self.assertTrue(result.get("new_chat_required"), result)
        self.assertEqual(self.api.call_count, 1)
        self.assertNotIn("10 000", str(result))
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.guest.get(self.path).status_code, 403)
        self.send(command("message", text="Сколько в заявке?"), 403)
        self.assertEqual(self.business_data(), before)

    def test_name_survives_submission_but_does_not_cross_chats(self):
        self.open("sport")
        self.turn("Меня зовут Даниил", "name_ru", "word:3")
        self.send(accept(self.issue(LESSON)))
        self.assertIn("Даниил", self.turn("Здравствуйте", "greet_ru", submitted=True))
        first = self.path, self.guest
        self.open("sport")
        self.assertIsNone(self.name())
        self.assertNotIn("Даниил", self.turn("Здравствуйте", "greet_ru"))
        self.turn("Меня зовут Айбек", "name_ru", "word:3")
        self.assertEqual(self.name(), "Айбек")
        self.path, self.guest = first
        self.assertEqual(self.name(), "Даниил")
        greeting = self.turn("Здравствуйте", "greet_ru", submitted=True)
        self.assertIn("Даниил", greeting)
        self.assertNotIn("Айбек", greeting)
