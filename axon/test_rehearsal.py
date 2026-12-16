"""Only synthetic data. Exercise both successful and interrupted draft sessions."""
import os
from unittest.mock import patch

from django.apps import apps
from django.test import TestCase, override_settings

from . import rehearsal
from .models import Profile
from .test_api import HOTEL, BASE, Lab, post
from .test_knowledge import ENTRY
from .test_phrases import ALIAS


def inventory():
    return {m.__name__: m.objects.count() for m in apps.get_app_config("axon").get_models()}


@override_settings(AXON_FIXTURES=True)
class DraftTrials(Lab, TestCase):
    def trial(self, messages, revision=2, url=HOTEL, status=200, actor=None):
        initial = inventory()
        profile = Profile.objects.get(code=url.rsplit("/", 1)[-1])
        response = post(actor or self.admin, url, {"action": "test_chat", "revision": revision,
                                                  "messages": messages})
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(inventory(), initial)
        current = Profile.objects.get(pk=profile.pk)
        self.assertEqual((current.active_id, current.draft, current.draft_revision),
                         (profile.active_id, profile.draft, profile.draft_revision))
        return response.json()

    def test_quote_in_trial_is_not_redeemable(self):
        script = ["Нужен номер с 31 декабря 2026 по 2 января 2027, двое взрослых, один номер, без детей"]
        data = self.trial(script)
        self.assertTrue(data["simulation"])
        self.assertEqual(data["steps"][0]["calculation"], {
            "total": "20000.00", "currency": "KGS", "simulation": True, "rate_id": "ny-package"})
        self.assertNotIn("offer", data["steps"][0])
        with self.settings(AXON_FIXTURES=False):
            step = self.trial(script)["steps"][0]
            self.assertIsNone(step["calculation"])
            self.assertEqual(step["mode"], "waiting")

    def test_draft_only_phrases_live_faq_and_transfer(self):
        cfg = self.admin.get(HOTEL).json()["config"] | {"phrases": [ALIAS]}
        self.assertEqual(post(self.admin, HOTEL, {"action": "save", "config": cfg, "revision": 2}).status_code, 200)
        self.assertEqual(post(self.admin, HOTEL+"/knowledge", {"action": "publish", "revision": 0,
                                                               "entries": [ENTRY]}).status_code, 200)
        data = self.trial([ALIAS["phrase"], "с 10 по 12 февраля", "Где вход?", "2027", "Оператор", "да"], 3)
        self.assertEqual(data["skipped"], 1)
        first, dates, answer, complete, stop = data["steps"]
        self.assertEqual(first["fields"], {"category": "Family"})
        self.assertTrue(dates["awaiting_year"] and answer["awaiting_year"])
        self.assertEqual(answer["reply"], ENTRY["answer"])
        self.assertIn("adults", answer["missing"])
        self.assertIn("очереди", stop["notification"])
        self.assertEqual(complete["fields"]["check_in"], "2027-02-10")
        self.assertEqual((stop["mode"], stop["reason"]), ("waiting", "human_requested"))

    def test_unpublished_profile_and_opt_in_never_call_external_provider(self):
        url = BASE + "/profiles/new"
        post(self.admin, url, {"action": "create", "template": "general", "revision": 0})
        with patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk)}), \
                patch("axon.core.openai_provider.provide") as remote:
            data = self.trial(["Как это работает?", "Тема: Тест", "нет"], 1, url)
            remote.assert_not_called()
        self.assertEqual(data["steps"][-1]["stage"], "review")
        self.assertIsNone(Profile.objects.get(code="new").active_id)

    def test_no_side_effects_after_mid_scenario_failure(self):
        original = rehearsal.simulate
        def abort(*args):
            result = original(*args)
            if args[-1] == "сбой":
                raise ValueError("test")
            return result
        with patch.object(rehearsal, "simulate", side_effect=abort):
            self.trial(["2 взрослых", "сбой"], status=400)

    def test_editor_rights_example_limits_and_version(self):
        employee, _ = self.employee("person")
        self.trial(["Проверка"], actor=employee, status=403)
        self.trial(["Проверка"], actor=self.guest, status=403)
        self.trial(["Проверка"], revision=1, status=409)
        for msgs in ([], ["x"] * 21, [" "], [{"action": "grant"}], ["x" * 8001]):
            self.trial(msgs, status=400)
        self.trial(["x" * 8000])
        self.assertEqual(self.trial(["Хочу йогу", "трое участников", "Оператор"],
                                    url=BASE + "/profiles/sport")["steps"][1]["fields"],
                         {"service": "yoga", "participants": 3})
