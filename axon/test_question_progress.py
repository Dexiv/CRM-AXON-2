"""No live credentials or network. Test the prompt route through complete guest turns."""
import json
import os
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from .core import openai_provider
from .models import Case, CaseEvent, Offer
from .test_api import BASE, Lab, command, post
from .test_instructions import example
from .test_prompt_flow import proposal


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class QuestionProgress(Lab, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "synthetic"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def apparel(self):
        for data in (dict(action="create", revision=0, template="general"),
                     dict(action="save", revision=1, config=example("apparel")),
                     dict(action="publish", revision=2)):
            self.assertEqual(post(self.admin, BASE + "/profiles/apparel", data).status_code, 200)
        self.open("apparel")

    def say(self, text, *changes, ask=""):
        def read(body, key):
            packet = json.loads(json.loads(body)["input"])
            return proposal(*changes, ask=ask if "missing" in packet else "")
        self.transport.side_effect = read
        return self.send(command("message", text=text))

    def test_restatement_cannot_reset_intake_question_limit(self):
        self.apparel()
        repeated = ("item", "Худи", "худи")
        first = self.say("Нужно худи", repeated, ask="size")
        again = self.say("Именно худи", repeated, ask="size")
        self.assertEqual(again["reply"], first["reply"])
        last = self.say("Да, худи", repeated, ask="size")
        self.assertEqual(last["mode"], "waiting")
        self.assertNotIn("reply", last)
        self.assertEqual(CaseEvent.objects.filter(kind="fields").count(), 1)
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"item": "Худи"})

    def test_fresh_answer_allows_the_next_clarification(self):
        self.apparel()
        item = ("item", "Худи", "худи")
        self.say("Нужно худи", item, ask="size")
        self.say("Именно худи", item, ask="size")
        size = ("size", "M", "M")
        self.say("M", size, ask="color")
        again = self.say("Размер M", size, ask="color")
        self.assertEqual(again["mode"], "auto")
        self.assertEqual(again["fields"], {"item": "Худи", "size": "M"})
        self.assertEqual(again["reply"], example("apparel")["assistant"]["questions"]["color"])

    def test_sport_restatement_cannot_reset_question_limit(self):
        self.open("sport")
        item = ("service", "yoga", "йога")
        first = self.say("Интересует йога", item, ask="kind")
        again = self.say("Да, йога", item, ask="kind")
        self.assertEqual(first["reply"], again["reply"])
        self.assertEqual(self.say("Всё ещё йога", item, ask="kind")["mode"], "waiting")
        self.assertEqual(CaseEvent.objects.filter(kind="fields").count(), 1)
        self.assertFalse(Offer.objects.exists())

    def test_no_new_fact_and_no_requested_question_do_not_prompt(self):
        self.send(command("quote", fields={"rooms": 1}))
        result = self.say("Опять один номер", ("rooms", "1", "один номер"))
        self.assertEqual(result["mode"], "waiting")
        self.assertNotIn("reply", result)
        self.assertFalse(Offer.objects.exists())

    def test_explicit_recheck_of_same_count_still_advances(self):
        self.send(command("quote", fields={"rooms": 1}))
        case = Case.objects.get()
        case.focus.update(recheck=["rooms"], clarified=True)
        case.save(update_fields=["focus"])
        result = self.say("Один номер", ("rooms", "1", "Один номер"))
        self.assertEqual(result["mode"], "auto")
        self.assertNotIn("rooms", result["missing"])
        case.refresh_from_db()
        self.assertNotIn("recheck", case.focus)
        self.assertNotIn("clarified", case.focus)

    def test_rejected_date_is_not_progress_but_gets_one_useful_hint(self):
        item = ("check_in", "2025-01-01", "2025-01-01")
        first = self.say("Заезд 2025-01-01", item)
        self.assertIn("365", first["reply"])
        self.assertEqual(self.say("Снова 2025-01-01", item)["mode"], "waiting")
        self.assertFalse(CaseEvent.objects.filter(kind="fields").exists())
        self.assertFalse(Offer.objects.exists())
