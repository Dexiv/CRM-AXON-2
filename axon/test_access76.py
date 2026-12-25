"""3.2.3, 3.3.2 — explicit, bounded return to the same web draft."""
from datetime import timedelta
from secrets import token_hex
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Conversation
from .test_api import command, post
from .test_opening27 import OpeningLab, PATH, browser


@override_settings(AXON_FIXTURES=True)
class DraftAccess(OpeningLab, TestCase):
    def setUp(self):
        super().setUp()
        self.clock = timezone.now()
        self.enterContext(patch("django.utils.timezone.now", side_effect=lambda: self.clock))
        self.enterContext(patch("django.core.signing.time", SimpleNamespace(time=lambda: self.clock.timestamp())))

    def start(self, **kwargs):
        self.data = {**self.body, "remember_draft": True, **kwargs}
        self.first = post(self.browser, PATH, self.data).json()
        self.browser.defaults["HTTP_X_CHAT_TOKEN"] = self.first["token"]
        self.url = PATH + "/" + self.first["id"]

    def access(self, action="resume", client=None, **kwargs):
        data = {"action": action, "opening_key": self.body["opening_key"], **kwargs}
        return post(client or self.browser, self.url + "/draft-access", data)

    def resume(self):
        result = self.access()
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(set(result.json()), {"token", "draft_access_until"})
        self.assertEqual(result.json()["draft_access_until"], self.first["draft_access_until"])
        self.browser.defaults["HTTP_X_CHAT_TOKEN"] = result.json()["token"]
        self.assertEqual(self.browser.get(self.url).status_code, 200)

    def test_return_on_day_three_does_not_extend_opening(self):
        self.start()
        self.clock += timedelta(days=2)
        self.assertEqual(self.browser.get(self.url).status_code, 403)
        self.assertEqual(post(self.browser, PATH, self.data).status_code, 403)
        self.resume()
        self.assertEqual(post(self.browser, self.url, command("new_case")).status_code, 403)
        self.clock += timedelta(days=4, hours=23)
        self.assertEqual(self.browser.get(self.url).status_code, 403)
        self.resume()
        self.clock += timedelta(hours=1, seconds=1)
        self.assertEqual(self.browser.get(self.url).status_code, 403)
        self.assertEqual(self.access().status_code, 403)
        self.counts(1)

    def test_cookie_key_and_signed_scope_are_all_necessary(self):
        self.start(profile="sport")
        other = browser()
        other.defaults["HTTP_X_CHAT_TOKEN"] = self.first["token"]
        self.assertEqual(self.access(client=other).status_code, 403)
        self.assertEqual(self.access(opening_key=token_hex(32)).status_code, 403)
        second = post(self.browser, PATH, dict(self.data, opening_key=token_hex(32))).json()
        self.browser.defaults["HTTP_X_CHAT_TOKEN"] = second["token"]
        self.assertEqual(self.access().status_code, 403)
        self.browser.defaults["HTTP_X_CHAT_TOKEN"] = self.first["token"]
        self.clock += timedelta(days=2)
        self.resume()
        other.defaults["HTTP_X_CHAT_TOKEN"] = self.browser.defaults["HTTP_X_CHAT_TOKEN"]
        self.assertEqual(other.get(self.url).status_code, 403)
        self.assertEqual(self.access(client=other).status_code, 403)
        self.assertEqual(self.access("forget", client=other).status_code, 403)
        self.assertEqual(self.browser.get(self.url).status_code, 200)

    def test_retention_is_opt_in_only_and_cannot_be_added_by_retry(self):
        self.assertEqual(post(self.browser, PATH, {"profile": "hotel", "remember_draft": True}).status_code, 400)
        self.assertEqual(post(self.browser, PATH, dict(self.body, remember_draft=1)).status_code, 400)
        self.start(remember_draft=False)
        self.assertNotIn("draft_access_until", self.first)
        self.assertIsNone(post(self.browser, PATH, dict(self.body, remember_draft=True)).json()["draft_access_until"])
        self.assertEqual(self.access().status_code, 403)
        self.clock += timedelta(days=2)
        self.assertEqual(self.access().status_code, 403)
        self.counts(1)

    def test_forget_revokes_resumed_credentials_and_retries_cannot_reenable(self):
        self.start()
        self.resume()
        for _ in range(2):
            self.assertEqual(self.access("forget").json(), {"remembered": False})
        self.assertEqual(self.browser.get(self.url).status_code, 403)
        self.assertIsNone(post(self.browser, PATH, self.data).json()["draft_access_until"])
        self.assertEqual(self.access().status_code, 403)
        self.browser.defaults["HTTP_X_CHAT_TOKEN"] = self.first["token"]
        self.assertEqual(self.browser.get(self.url).status_code, 200)
        self.clock += timedelta(days=2)
        self.assertEqual(self.access().status_code, 403)

    def test_multiple_cases_are_out_of_scope(self):
        self.start()
        self.resume()
        renewed = self.browser.defaults["HTTP_X_CHAT_TOKEN"]
        self.browser.defaults["HTTP_X_CHAT_TOKEN"] = self.first["token"]
        self.assertEqual(post(self.browser, self.url, command("new_case")).status_code, 200)
        self.assertEqual(self.access().status_code, 403)
        self.browser.defaults["HTTP_X_CHAT_TOKEN"] = renewed
        self.assertEqual(self.browser.get(self.url).status_code, 403)

    def test_handoff_ends_eligibility(self):
        self.start()
        self.assertEqual(post(self.browser, self.url, command("handoff")).status_code, 200)
        self.clock += timedelta(days=2)
        self.assertEqual(self.access().status_code, 403)

    def test_submitted_case_is_not_a_draft(self):
        self.start()
        Conversation.objects.get().cases.update(stage="requested")
        self.clock += timedelta(days=2)
        self.assertEqual(self.access().status_code, 403)
