"""ТЗ 3.2.1, 3.2.6. Synthetic multi-turn checks with only model HTTP replaced."""
import json
import os
from datetime import timedelta
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from .core import openai_provider
from .models import Offer, Operation, Submission
from .test_api import BASE, Lab, accept, command, post
from .test_instructions import APPAREL, example
from .test_knowledge import ENTRY, Editor
from .test_prompt_flow import proposal


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class LongDialogues(Editor, Lab, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {
            "AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_MODEL": "synthetic",
            "AXON_OPENAI_API_KEY": "synthetic"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def say(self, text, *changes, intent="update", mode="auto"):
        self.transport.reset_mock()
        self.transport.return_value = proposal(*changes, intent=intent)
        result = self.ask(text)
        self.assertEqual(result["mode"], mode, text)
        self.assertTrue(self.transport.called, text)
        self.packet = json.loads(json.loads(self.transport.call_args_list[0].args[0])["input"])
        self.assertEqual(self.packet["text"], text)
        return result

    def directions(self):
        result = self.say(ENTRY["questions"][0], intent="clarify")
        self.assertEqual(result["reply"], ENTRY["answer"])
        self.assertEqual(result["knowledge"]["key"], ENTRY["key"])

    def test_sport_switch_and_return_require_a_fresh_session_and_price(self):
        self.open("sport")
        self.publish_faq(url=BASE + "/profiles/sport/knowledge")
        self.say("Хочу на йогу", ("service", "yoga", "йогу"))
        self.say("Разовое занятие", ("kind", "class", "Разовое занятие"))
        self.directions()
        self.say("Уточню состав группы", intent="pause")
        self.say("2", ("participants", "2", "2"))
        self.assertEqual(self.packet["asked"], ["participants"])
        self.assertEqual(self.packet["facts"], {"service": "yoga", "kind": "class"})
        first = self.say("slot-1", ("session_id", "slot-1", "slot-1"))["offer"]
        self.assertEqual(first["total"], "1000.00")
        self.say("Спасибо", intent="acknowledge")
        self.directions()
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], first["id"])

        switched = self.say("Вместо йоги хочу плавание", ("service", "swimming", "плавание"))
        self.assertEqual(switched["missing"], ["session_id"])
        state = self.guest.get(self.path).json()
        self.assertIsNone(state["offer"])
        self.assertEqual(state["fields"], {"service": "swimming", "kind": "class", "participants": 2})
        self.send(accept(first), 409)
        self.say("Теперь нас 3 человека", ("participants", "3", "3 человека"))
        self.assertNotIn("session_id", self.packet["facts"])
        unavailable = self.say("Хочу абонемент", ("kind", "membership", "абонемент"))
        self.assertEqual(unavailable["reason"], "no_match")
        self.assertNotIn("offer", unavailable)
        self.assertNotIn(first["total"], unavailable["reply"])
        self.say("Всё-таки разовое занятие", ("kind", "class", "разовое занятие"))
        back = self.say("Возвращаемся на йогу", ("service", "yoga", "йогу"))
        self.assertEqual(back["missing"], ["session_id"])
        self.assertEqual(Offer.objects.count(), 1)
        second = self.say("slot-1", ("session_id", "slot-1", "slot-1"))["offer"]
        self.assertEqual(self.packet["asked"], ["session_id"])
        self.assertEqual(second["total"], "1500.00")
        self.assertNotEqual(first["id"], second["id"])

        final = self.say("Лучше абонемент", ("kind", "membership", "абонемент"))
        self.assertNotIn("slot-1", final["reply"])
        offer = final["offer"]
        self.assertEqual((offer["rate_id"], offer["total"]), ("yoga-membership", "9000.00"))
        self.assertIsNone(offer["calculation"]["session"])
        self.assertEqual(offer["calculation"]["quantity"], 3)
        self.send(accept(second), 409)
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(self.send(accept(offer))["stage"], "requested")
        self.assertEqual(str(Operation.objects.get().offer_id), offer["id"])

    def test_apparel_only_the_corrected_review_can_be_submitted(self):
        url = BASE + "/profiles/apparel"
        for data in (dict(action="create", revision=0, template="general"),
                     dict(action="save", revision=1, config=example("apparel")),
                     dict(action="publish", revision=2)):
            response = post(self.admin, url, data)
            self.assertEqual(response.status_code, 200, response.content)
        self.open("apparel")
        self.publish_faq(url=url + "/knowledge")
        self.say("Ищу худи для прогулок", ("item", "Худи", "худи"))
        self.directions()
        self.say("Минутку, сверюсь с биркой", intent="pause")
        self.say("M", ("size", "M", "M"))
        self.assertEqual(self.packet["asked"], ["size"])
        self.say("Синий", ("color", "Синий", "Синий"))
        self.say("Спасибо", intent="acknowledge")
        self.directions()
        self.say("1", ("quantity", "1", "1"))
        self.assertEqual(self.packet["asked"], ["quantity"])
        draft = self.say("Самовывоз", ("fulfillment", "Самовывоз", "Самовывоз"))
        self.assertEqual((draft["stage"], draft["fields"]), ("review", APPAREL))

        self.say("Исправьте размер на XL", ("size", "XL", "XL"))
        self.assertEqual(self.packet["facts"], APPAREL)
        self.directions()
        self.say("Цвет всё-таки белый", ("color", "Белый", "белый"))
        final = self.say("Нужно 3 штуки", ("quantity", "3", "3 штуки"))
        expected = {**APPAREL, "size": "XL", "color": "Белый"}
        self.assertEqual(self.packet["facts"], expected)
        for fragment in ("для прогулок", "сверюсь с биркой", ENTRY["answer"], "shipping_address"):
            self.assertNotIn(fragment, str(self.packet))
        self.assertEqual(final["stage"], "review")
        self.assertEqual(final["fields"], {**expected, "quantity": 3})
        self.send(command("submit", revision=draft["revision"]), 409)
        self.assertFalse(Submission.objects.exists())
        self.send(command("submit", revision=final["revision"]))
        self.assertEqual(Submission.objects.get().snapshot, final["fields"])

    def test_sport_detour_does_not_extend_a_question_or_erase_known_facts(self):
        self.open("sport")
        self.publish_faq(url=BASE + "/profiles/sport/knowledge")
        self.say("Абонемент на йогу", ("kind", "membership", "Абонемент"),
                 ("service", "yoga", "йогу"))
        self.now.return_value += timedelta(minutes=14)
        self.directions()
        self.assertEqual(self.packet["asked"], ["participants"])
        self.say("Сейчас уточню", intent="pause")
        self.now.return_value += timedelta(minutes=1)
        self.say("2", ("participants", "2", "2"), mode="waiting")
        self.assertEqual(self.packet["asked"], [])
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"service": "yoga", "kind": "membership"})
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())
