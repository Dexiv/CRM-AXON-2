"""§3.2.1, §3.2.3–6. Long pauses preserve group sizes, never old authority."""
import json
from datetime import timedelta

from django.test import TestCase, override_settings

from . import studio, test_intake73
from .models import CaseEvent, Offer, Operation
from .test_api import command
from .test_intake64 import PreviewLab
from .test_model_transport import answer, response


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Session76(PreviewLab, TestCase):
    start = test_intake73.SessionReview.start
    compare = test_intake73.SessionReview.compare
    action = test_intake73.SessionReview.action

    def publish_rate(self, **updates):
        self.config["catalog"]["yoga-class"].update(updates)
        studio.change(self.org, self.actor, "sport", dict(action="save", revision=4, config=self.config))
        studio.change(self.org, self.actor, "sport", dict(action="publish", revision=5))

    def pause(self):
        self.start()
        self.compare(2)
        self.compare(4)
        old = self.action()
        self.now.return_value += timedelta(days=50)
        self.assertNotIn("choice_id", self.guest.get(self.path).json())
        self.send(old, 409)
        return old

    def recall(self, during=None, *, text="How much is the second option now?", check="unchanged"):
        vote = answer("compare_en", [], "v1")
        def readings():
            if during:
                during()
            yield response(dict(vote, voice="en:price"))
            yield response(vote)
            yield response(answer(check, []))
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = readings()
        result = self.send(command("message", text=text))
        self.assertGreaterEqual(self.api.call_count, 2)
        for call in self.api.call_args_list[:2]:
            view = json.loads(json.loads(call.args[0])["input"])["comparison"]
            self.assertTrue(view["recheck"])
            self.assertEqual(view["order"], ["original", "v1", "v2"])
            self.assertEqual(view["options"]["v1"], {"participants": 2})
            self.assertFalse({"_preview_version", "slot", "rate", "total", "choice_id"} & view.keys())
        self.assertEqual(self.guest.get(self.path).json()["fields"]["participants"], 3)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())
        return result

    def test_reprice_before_new_form_and_keep_consent_separate(self):
        old = self.pause()
        self.publish_rate(unit="700.00")
        result = self.recall()
        self.assertIn("1 400 KGS", result["reply"])
        self.assertNotIn("?", result["reply"])
        fresh = self.action()
        self.assertNotEqual(fresh["choice_id"], old["choice_id"])
        self.send(old, 409)
        offer = self.send(fresh)["offer"]
        self.assertEqual(offer["total"], "1400.00")
        self.assertEqual(offer["calculation"]["quantity"], 2)
        self.assertFalse(Operation.objects.exists() or CaseEvent.objects.filter(kind="consent").exists())

    def test_availability_is_read_only_and_a_change_still_needs_verification(self):
        self.pause()
        result = self.recall(text="Back again, is there still room for the second option?")
        self.assertIn("1 000 KGS", result["reply"])
        self.assertNotIn("?", result["reply"])
        self.assertIn("choice_id", result)
        self.now.return_value += timedelta(days=1)
        result = self.recall(text="Second option but can we bring someone else?", check="other")
        self.assertNotIn("KGS", result["reply"])
        self.assertNotIn("choice_id", result)

    def test_fresh_pointer_still_expires(self):
        self.pause()
        self.assertIn("1 000 KGS", self.recall()["reply"])
        fresh = self.action()
        self.now.return_value += timedelta(seconds=300)
        self.send(fresh, 409)
        self.assertNotIn("choice_id", self.guest.get(self.path).json())

    def test_republication_during_recheck_cannot_authorize_price(self):
        self.pause()
        result = self.recall(lambda: self.publish_rate(unit="700.00"))
        self.assertNotIn("KGS", result["reply"])
        self.assertNotIn("choice_id", result)
        self.assertIn("1 400 KGS", self.recall()["reply"])

    def test_active_review_policy_is_respected(self):
        self.pause()
        self.config["assistant"]["review_changes"] = {"participants": "changed"}
        self.publish_rate(unit="700.00")
        result = self.recall()
        self.assertIn("1 400 KGS", result["reply"])
        self.assertNotIn("choice_id", result)

    def test_no_stock_means_no_form(self):
        self.pause()
        self.publish_rate(stock=1)
        result = self.recall()
        self.assertNotIn("KGS", result["reply"])
        self.assertNotIn("choice_id", result)

    def test_outage_does_not_erase_the_second_group(self):
        self.pause()
        with override_settings(AXON_FIXTURES=False):
            result = self.recall()
        self.assertNotIn("KGS", result["reply"])
        self.assertNotIn("choice_id", result)
        self.assertIn("1 000 KGS", self.recall()["reply"])

    def test_expired_question_cannot_bind_a_new_message(self):
        self.pause()
        vote = answer("compare_en", [], "ambiguous")
        self.api.side_effect = [response(dict(vote, voice="en:price")), response(vote)]
        self.send(command("message", text="Which price?"))
        self.chat.refresh_from_db()
        self.assertTrue(self.chat.case.focus["session_preview"]["asking"])
        self.now.return_value += timedelta(seconds=900)
        self.assertIn("1 000 KGS", self.recall()["reply"])
        data = json.loads(json.loads(self.api.call_args_list[0].args[0])["input"])
        self.assertFalse(data["comparison"]["awaiting_quantity"])
        self.assertFalse(data.get("asked"))

    def test_different_session_cannot_replace_the_original(self):
        self.pause()
        self.publish_rate(session_id="slot-2")
        self.api.reset_mock(side_effect=True)
        self.api.return_value = response(dict(answer("clarify", [], "session_id"), voice="en"))
        result = self.send(command("message", text="How much is the second option now?"))
        data = json.loads(json.loads(self.api.call_args_list[0].args[0])["input"])
        self.assertNotIn("comparison", data)
        self.assertNotIn("choice_id", result)
        self.assertFalse(Operation.objects.exists() or Offer.objects.exists())
