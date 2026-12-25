"""§§3.2.1, 3.2.3–5. Only the disputed date may be asked for again."""
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Aftercare, Operation
from .test_api import Lab, accept, command
from .test_changes34 import STAY
from .test_guard35 import read
from .test_model_transport import change


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DateClarification(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_AFTERCARE_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.send(accept(self.issue(STAY)))

    def test_disjoint_dates_have_no_authority_and_keep_the_public_field(self):
        def vote(field, source):
            return read("change", 1, [change(field, "+1D", source)])

        self.model.side_effect = [vote("check_out", "на день позже"), vote("check_out", "на сутки раньше")]
        result = self.send(command("message", text="Выезд на день позже или на сутки раньше?"))
        self.assertEqual((result["intent"], result["proposal"]), ("clarify", None))
        self.assertIn("Выезд", result["reply"])
        self.assertNotIn("2027", result["reply"])
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(Operation.objects.count(), 1)
        self.assertFalse(Aftercare.objects.exists())

    def test_different_fields_do_not_focus_one_of_them(self):
        self.model.side_effect = [read("change", 1, [change(key, "+1D", "на один день позже")])
                                  for key in ("check_in", "check_out")]
        result = self.send(command("message", text="На самом деле на один день позже"))
        self.assertIsNone(result["proposal"])
        self.assertNotIn("Выезд", result["reply"])
        self.assertNotIn("Заезд", result["reply"])
        self.assertFalse(Aftercare.objects.exists())


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SubmissionInstructions(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_API_KEY="synthetic", AXON_OPENAI_MODEL="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))

    def test_how_to_send_is_information_only_in_both_profiles(self):
        from .test_changes34 import LESSON
        for code, fields, lang, phrase in (("hotel", STAY, "ru", "форме"), ("sport", LESSON, "en", "form")):
            self.open(code)
            quote = self.issue(fields)
            self.model.return_value = read("price_submit_" + lang)
            self.model.reset_mock()
            result = self.send(command("message", text="How do I send this to sales?"))
            self.assertEqual(result["mode"], "auto")
            self.assertIn(phrase, result["reply"])
            self.assertEqual(self.model.call_count, 2)
            self.assertEqual(self.guest.get(self.path).json()["offer"], quote)
            self.assertFalse(Operation.objects.exists())

    def test_explicit_handoff_wins_on_verification(self):
        self.issue(STAY)
        self.model.side_effect = [read("price_submit_ru"), read("handoff")]
        result = self.send(command("message", text="Как оформить? Лучше позовите сотрудника сюда"))
        self.assertEqual(result["mode"], "waiting")
        self.assertIn("очереди", result["queue_notice"])
        self.assertFalse(Operation.objects.exists())
