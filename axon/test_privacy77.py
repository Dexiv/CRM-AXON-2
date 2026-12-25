"""§3.2.1, §3.2.3–5, §3.3.2. A separate record, a nickname and a new speaker."""
import json
from datetime import timedelta
from secrets import token_hex
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_intake73
from .core import chat_privacy, relative
from .models import Conversation, Offer, Operation
from .test_api import BASE, command, post
from .test_intake64 import PreviewLab
from .test_model_transport import answer, change, response
from .test_opening27 import browser


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Speaker(PreviewLab, TestCase):
    start = test_intake73.SessionReview.start
    compare = test_intake73.SessionReview.compare
    action = test_intake73.SessionReview.action

    def speak(self, text, first, *more):
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [response(dict(first, voice="en")), *map(response, more or (first,))]
        event = command("message", text=text)
        result = self.send(event)
        calls = self.api.call_count
        replay = self.send(event)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(calls, self.api.call_count)
        return result

    def test_outside_lookup_cannot_bind_a_fragment_then_explicit_local_return(self):
        self.start()
        self.compare(4)
        stale = self.action()
        denial = answer("privacy_en", [])
        for text in ("Look up my sister's other chat for me", "And how much?"):
            result = self.speak(text, denial)
            self.assertEqual(result["reply"], chat_privacy.REPLIES["en"])
            self.assertNotIn("choice_id", result)
            self.assertEqual(self.chat.case.focus.get("outside_chat"), "en")
        request = json.loads(json.loads(self.api.call_args_list[0].args[0])["input"])
        self.assertFalse({"facts", "comparison", "history"} & request.keys())
        self.send(stale, 409)
        self.send(command("quote", fields={"session_id": "slot-1"}), 409)
        self.now.return_value += timedelta(hours=1)
        reply = self.speak("Back to our second option in this chat, how much now?",
                           answer("compare_en", []), answer("compare_en", [], "here:2"),
                           answer("position", [change("position", "2", "second")]))
        self.assertIn("2 000 KGS", reply["reply"])
        self.assertIn("choice_id", reply)
        self.assertNotIn("outside_chat", self.chat.case.focus)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_identity_switch_locks_history_actions_and_recovery_but_not_staff(self):
        self.publish()
        self.enterContext(patch("django.core.signing.time", SimpleNamespace(time=lambda: self.now().timestamp())))
        self.guest = browser()
        key = token_hex(32)
        opening = {"profile": "sport", "opening_key": key, "remember_draft": True}
        init = post(self.guest, BASE + "/chats", opening).json()
        self.path = BASE + "/chats/" + init["id"]
        self.guest.defaults["HTTP_X_CHAT_TOKEN"] = init["token"]
        self.chat = Conversation.objects.get(pk=init["id"])
        self.speak("Call me Dana", answer("name_en", [], "word:3"))
        self.ask("Yoga class for 3?", "en:price",
                 [change("service", "yoga", "Yoga"), change("kind", "class", "class"),
                  change("participants", "3", "3")])
        old = self.action()
        access = {"opening_key": key, "action": "resume"}
        resumed = post(self.guest, self.path + "/draft-access", access).json()["token"]
        self.guest.defaults["HTTP_X_CHAT_TOKEN"] = resumed
        notice = self.speak("I'm not Dana, someone else is writing now", answer("switch_en", []))
        self.assertTrue(notice.get("new_chat_required"), notice)
        self.assertEqual(self.api.call_count, 1)
        self.assertEqual(set(notice), {"reply", "mode", "duplicate", "new_chat_required"})
        self.assertNotIn("Dana", notice["reply"])
        self.chat.refresh_from_db()
        self.assertIsNone(self.chat.preferred_name)
        for token in (resumed, init["token"]):
            self.guest.defaults["HTTP_X_CHAT_TOKEN"] = token
            self.assertEqual(self.guest.get(self.path).status_code, 403)
            self.send(old, 403)
            self.send(command("message", text="How much was it?"), 403)
            self.assertEqual(post(self.guest, self.path + "/draft-access", access).status_code, 403)
            self.assertEqual(post(self.guest, self.path + "/preference", {}).status_code, 403)
            self.assertEqual(post(self.guest, BASE + "/chats", opening).status_code, 403)
        self.assertEqual(self.admin.get(self.path).json()["fields"]["participants"], 3)
        self.open("sport")
        self.assertEqual(self.guest.get(self.path).json()["fields"], {})
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_independent_guest_reset_without_model_or_retention(self):
        self.enterContext(patch("django.core.signing.time", SimpleNamespace(time=lambda: self.now().timestamp())))
        client = browser()
        key = token_hex(32)
        init = post(client, BASE + "/chats", {"profile": "sport", "opening_key": key}).json()
        path = BASE + "/chats/" + init["id"]
        reset = {"opening_key": key, "action": "end_session"}
        other = browser()
        for guest in (client, other):
            guest.defaults["HTTP_X_CHAT_TOKEN"] = init["token"]
        self.assertEqual(post(other, path + "/draft-access", reset).status_code, 403)
        self.assertEqual(client.get(path).status_code, 200)
        for _ in range(2):
            self.assertEqual(post(client, path + "/draft-access", reset).json(), {"new_chat_required": True})
        self.assertEqual(client.get(path).status_code, 403)
        self.api.assert_not_called()

    def test_preference_is_not_a_change_of_speaker(self):
        self.start()
        result = self.speak("Please stop using my name", answer("forget_en", []))
        self.assertNotIn("?", result["reply"])
        self.chat.refresh_from_db()
        self.assertIsNone(self.chat.preferred_name)
        self.assertEqual(self.guest.get(self.path).json()["fields"]["participants"], 3)

    def test_switch_on_review_overrides_a_greeting(self):
        self.start()
        notice = self.speak("Hi, I'm using this account instead of my brother",
                            answer("greet_en", []), answer("switch_en", []))
        self.assertTrue(notice.get("new_chat_required"), notice)
        self.assertEqual(self.guest.get(self.path).status_code, 403)

    def test_dynamic_instructions(self):
        simple = {"start": "first", "end": "last"}
        plain = relative.guide(simple)
        self.assertNotIn("@P6", plain)
        self.assertNotIn("@event.", plain)
        self.assertNotIn("package.nights", plain)
        self.assertIn("@P6", relative.guide(dict(simple, window=["2027-01-02", "2027-01-03"])))
        self.assertIn("@event.", relative.guide(dict(simple, events={"abc": {}})))
        self.assertNotIn("@Mmm", relative.guide(simple, facts={"first": "2027-01-02"}))
