"""§§3.2.1, 3.2.3–4. The display can omit a code, never the link to the priced session."""
import os
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from .core import openai_provider
from .extensions.sales_flow import _session_preview_text
from .models import Operation
from .test_api import Lab, command
from .test_guard35 import read


class PreviewText(SimpleTestCase):
    one = ("a-1", "first", {"label": "Демо · Пилатес", "total": "750.50"})
    two = ("b-2", "second", {"label": "Пилатес", "total": "1200.00"})

    def test_solo_display_needs_no_code_or_group_wording(self):
        text = _session_preview_text([self.one], "KGS", implicit=True, solo=True)
        self.assertEqual(text, "Демо · Пилатес — 750,5 KGS. Вам подходит это занятие?")

    def test_multiple_sessions_with_same_name_are_distinguishable(self):
        text = _session_preview_text([self.one, self.two], "KGS", implicit=False, solo=False)
        self.assertIn("Пилатес (a-1) — 750,5 KGS за всю группу.", text)
        self.assertIn("Пилатес (b-2) — 1 200 KGS за всю группу.", text)
        self.assertIn("пришлите код в скобках", text)
        self.assertNotIn("подходит это занятие", text)

    def test_when_context_cannot_bind_an_answer_keep_the_code(self):
        text = _session_preview_text([self.one], "KGS", implicit=False, solo=True)
        self.assertIn("Пилатес (a-1)", text)
        self.assertIn("пришлите код в скобках", text)


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SessionQuote(Lab, TestCase):
    fields = dict(service="yoga", kind="class", participants=3)

    def test_one_displayed_choice_preserves_the_session_without_repeating_its_code(self):
        self.open("sport")
        preview = self.send(command("quote", fields=self.fields))
        self.assertEqual(preview["reply"], "Демо · Йога — 1 500 KGS за всю группу. Вам подходит это занятие?")
        self.assertNotIn("offer", preview)
        with patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                        AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="offline"), patch.object(
                openai_provider, "_post", side_effect=[read("choose_displayed")] * 2):
            choice = self.send(command("message", text="Да, подходит."))
        self.assertEqual(choice["offer"]["calculation"]["session"], "slot-1")
        self.assertNotIn("slot-1", choice["reply"])
        self.assertIn("Итого 1 500 KGS", choice["reply"])
        self.assertIn("подтвердите отправку", choice["reply"])
        self.assertFalse(Operation.objects.exists())

    def test_explicit_choice_keeps_the_public_code(self):
        self.open("sport")
        reply = self.send(command("quote", fields=dict(self.fields, session_id="slot-1")))
        self.assertIn("Код занятия — slot-1.", reply["reply"])
