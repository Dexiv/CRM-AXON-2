"""§3.2.1–6. Exercise the HTTP and storage boundaries with synthetic provider data."""
import json
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import studio
from .core import openai_provider
from .models import Conversation, Offer, Operation
from .test_api import Lab, command
from .test_model_transport import answer, change, response


class PreviewLab(Lab):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="offline"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))
        self.config = studio.template("sport", "sport")
        self.config["catalog"]["yoga-class"]["translations"] = {
            "en": {"label": "Yoga", "terms": "Per person for one class"},
            "ky": {"label": "Йога", "terms": "Бир сабакка бир кишинин баасы"}}
        self.options = [change("service", "yoga", "yoga"), change("kind", "class", "class")]

    def publish(self):
        for action, revision in [("save", 2), ("publish", 3)]:
            data = dict(action=action, revision=revision)
            if action == "save":
                data["config"] = self.config
            studio.change(self.org, self.actor, "sport", data)
        self.open("sport")
        self.chat = Conversation.objects.get(pk=self.path.split("/")[-1])

    def ask(self, text, voice, changes, *, calls=2):
        plain = answer(changes=changes)
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(plain, voice=voice)), response(plain)]
        event = command("message", text=text)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(result["mode"], "auto", result)
        self.assertEqual(self.api.call_count, calls)
        one = json.loads(self.api.call_args_list[0].args[0])
        self.assertIn("voice", one["text"]["format"]["schema"]["required"])
        for call in self.api.call_args_list[1:]:
            two = json.loads(call.args[0])
            self.assertNotIn("voice", two["text"]["format"]["schema"]["properties"])
            self.assertNotIn("voice", json.loads(two["input"]))
        self.chat.refresh_from_db()
        return result["reply"]


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Language64(PreviewLab, TestCase):
    def test_price_alone_is_not_a_question_or_an_implicit_selection(self):
        self.publish()
        reply = self.ask("How much for a yoga class for 3?", "en:price",
                         self.options + [change("participants", "3", "3")])
        self.assertEqual(reply, "Demo · Yoga — 1 500 KGS for the whole group.")
        self.assertEqual(self.chat.reply_language, "en")
        self.assertFalse({"question", "displayed_option"} & self.chat.case.focus.keys())
        self.assertFalse(Offer.objects.exists())
        self.api.side_effect = [response(dict(answer("clarify", []), voice="keep"))] * 3
        self.send(command("message", text="Yes"))
        self.assertNotIn("single_option", json.loads(json.loads(self.api.call_args_list[2].args[0])["input"]))
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_bare_number_keeps_chat_language_and_price_purpose(self):
        self.publish()
        self.assertIn("How many", self.ask("How much for a yoga class?", "en:price", self.options))
        reply = self.ask("3", "keep", [change("participants", "3", "3")], calls=1)
        self.assertIn("1 500 KGS", reply)
        self.assertNotIn("?", reply)
        self.assertEqual(self.chat.reply_language, "en")
        self.assertEqual(self.chat.case.fields, {"service":"yoga", "kind":"class", "participants":3})
        self.open("sport")
        self.assertIsNone(Conversation.objects.get(pk=self.path.split("/")[-1]).reply_language)

    def test_switch_without_forgetting_earlier_choices(self):
        self.publish()
        self.ask("How much for a yoga class?", "en:price", self.options)
        reply = self.ask("Үч киши", "ky", [change("participants", "3", "Үч")])
        self.assertIn("бүт топ үчүн", reply)
        self.assertEqual(self.chat.reply_language, "ky")
        self.assertNotIn("?", reply)

    def test_real_selection_prompt_remains_available(self):
        self.publish()
        reply = self.ask("I'd like a yoga class for 3", "en",
                         self.options + [change("participants", "3", "3")])
        self.assertIn("Would this class work for you?", reply)
        self.assertIn("displayed_option", self.chat.case.focus)

    def test_hypothetical_quantity_is_not_a_selection_or_edit(self):
        self.publish()
        self.ask("Price for a yoga class for 3?", "en:price",
                 self.options + [change("participants", "3", "3")])
        for number, expected in ((2, "1 000 KGS"), (5, None)):
            group = f"{number} человека" if number == 2 else f"{number} человек"
            vote = answer("compare_ru", [change("participants", str(number), group)], "original")
            self.api.reset_mock(side_effect=True)
            self.api.side_effect = [response(dict(vote, voice="ru:price")), response(vote)]
            event = command("message", text=f"А если нас будет {group}?")
            reply = self.send(event)
            self.assertEqual(reply["mode"], "auto", reply)
            self.assertEqual(self.api.call_count, 2)
            self.assertTrue(self.send(event)["duplicate"])
            if expected:
                self.assertIn(expected, reply["reply"])
            else:
                self.assertNotIn("KGS", reply["reply"])
            self.assertEqual(self.chat.case.fields["participants"], 3)
            self.assertNotIn("displayed_option", self.chat.case.focus)
            self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_foreign_voice_cannot_authorize_anything(self):
        self.publish()
        self.api.return_value = response(dict(answer(changes=self.options), voice="approve"))
        self.send(command("message", text="yoga class"))
        self.chat.refresh_from_db()
        self.assertIsNone(self.chat.reply_language)
        self.assertFalse(self.chat.case.fields)
        self.assertFalse(Operation.objects.exists())

    def compare(self, text, changes, last=None):
        vote = answer("compare_ru", changes, "original")
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(vote, voice="ru:price")), response(vote)] + (
            [response(last)] if last else [])
        result = self.send(command("message", text=text))
        self.assertEqual(result["mode"], "auto", result)
        self.assertEqual(self.api.call_count, 3 if last else 2)
        self.assertEqual(self.chat.case.fields["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())
        return result["reply"]

    def test_separate_baseline_and_hypothetical_with_explicit_delta(self):
        self.publish()
        self.ask("Price for a yoga class for 3?", "en:price",
                 self.options + [change("participants", "3", "3")])
        total = [change("participants", "2", "нас будет двое")]
        detail = answer("breakdown", [change("decrease", 1, "один"), change("total", 2, "двое")])
        reply = self.compare("Если один не сможет и нас будет двое, сколько тогда?", total, detail)
        self.assertIn("1 000 KGS", reply)
        check = json.loads(json.loads(self.api.call_args.args[0])["input"])
        self.assertEqual(set(check), {"text", "previous_quantity"})
        self.assertEqual(check["previous_quantity"], 3)
        reply = self.compare("Напомните первоначальный вариант", [], answer("unchanged", []))
        self.assertIn("1 500 KGS", reply)
        first = json.loads(json.loads(self.api.call_args_list[0].args[0])["input"])
        self.assertEqual(first["comparison"]["options"], {
            "original":{"participants":3}, "v1":{"participants":2}})
        self.assertEqual(first["comparison"]["recent"], "v1")

    def test_wrong_delta_and_bare_reply_do_not_change_original(self):
        self.publish()
        self.ask("Price for a yoga class for 3?", "en:price",
                 self.options + [change("participants", "3", "3")])
        wrong = answer("breakdown", [change("increase", 1, "один"), change("total", 2, "двое")])
        reply = self.compare("Если один не сможет и нас будет двое?",
                             [change("participants", "2", "нас будет двое")], wrong)
        self.assertNotIn("KGS", reply)
        reply = self.ask("2", "keep", [change("participants", "2", "2")])
        self.assertIn("1 000 KGS", reply)
        self.assertEqual(self.chat.case.fields["participants"], 3)

    def test_business_translations_are_pinned_and_validated(self):
        self.config["assistant"]["question_translations"] = {"participants": {"en": "How many in your group?"}}
        self.publish()
        self.assertEqual(self.ask("How much for a yoga class?", "en:price", self.options),
                         "How many in your group?")
        for bad in ({"contact":{"en":"Your contact?"}}, {"participants":{"xx":"Group?"}},
                    {"participants":{"ky":"Bad"}}, {"participants":{"en":"One? Two?"}}):
            self.config["assistant"]["question_translations"] = bad
            with self.assertRaises(ValueError):
                studio.validate("sport", self.config)
