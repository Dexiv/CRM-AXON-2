"""§3.2.3–6. A remembered class is not permission to reuse an interrupted draft."""
from datetime import timedelta

from django.test import TestCase, override_settings

from . import test_intake73, test_memory65
from .core import deadline
from .models import Offer, Operation
from .test_api import command
from .test_intake64 import PreviewLab
from .test_model_transport import answer, response


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class InterruptedPreview(PreviewLab, TestCase):
    start = test_intake73.SessionReview.start
    action = test_intake73.SessionReview.action
    compare = test_memory65.Memory65.compare
    size = test_memory65.Memory65.size

    def interrupt(self):
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = deadline.ConnectFailed()
        event = command("message", text="One of us can't make it. Can you update this?")
        result = self.send(event)
        self.assertEqual(result["mode"], "auto")
        self.assertEqual(result["retry_message"], event["event_id"])
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.api.call_count, 1)
        self.assertNotIn("choice_id", result)

    def blocked(self, old):
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.send(old, 409)
        partial = command("quote", fields={"session_id": "slot-1"})
        self.assertEqual(self.send(partial, 409)["error"], "option_review_required")
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())
        self.assertEqual(self.guest.get(self.path).json()["fields"]["participants"], 3)

    def test_unread_change_blocks_stale_forms_even_after_a_successful_aside(self):
        old = self.start()
        self.interrupt()
        self.blocked(old)
        self.api.reset_mock(side_effect=True)
        self.api.return_value = response(dict(answer("pause", []), voice="en"))
        self.assertEqual(self.send(command("message", text="Just a minute."))["mode"], "auto")
        self.chat.refresh_from_db()
        self.assertNotIn("unsent_at", self.chat.case.focus)
        self.blocked(old)
        self.assertIn("1 000 KGS", self.size(2))
        self.assertNotEqual(old["choice_id"], self.action()["choice_id"])
        self.send(old, 409)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_long_detour_preserves_positions_but_not_the_old_action(self):
        self.start()
        self.size(2)
        self.size(4)
        for _ in range(3):
            self.assertIn("1 000 KGS", self.compare("And the second option?", "v1"))
            self.assertIn("2 000 KGS", self.compare("And the third option?", "v2"))
        old = self.action()
        self.interrupt()
        self.now.return_value += timedelta(days=2)
        self.blocked(old)
        self.assertIn("1 000 KGS", self.compare("Back now. How much for the second option?", "v1"))
        self.assertEqual(self.packet["comparison"]["order"], ["original", "v1", "v2"])
        self.assertTrue(self.packet["comparison"]["last_unpriced"])
        self.assertNotEqual(old["choice_id"], self.action()["choice_id"])
        self.send(old, 409)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_outside_topic_blocks_both_pointer_and_partial_form(self):
        old = self.start()
        case = self.chat.case
        case.focus["outside_chat"] = "en"
        case.save(update_fields=["focus"])
        self.blocked(old)
        self.open("sport")
        state = self.guest.get(self.path).json()
        self.assertNotIn("choice_id", state)
        self.assertEqual(state["fields"], {})
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_no_interruption_still_allows_original_group_review(self):
        self.start()
        draft = self.send(command("quote", fields={"session_id": "slot-1"}))
        self.assertEqual(draft["offer"]["total"], "1500.00")
        self.assertFalse(Operation.objects.exists())
