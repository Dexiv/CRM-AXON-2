"""Admin-managed names are local data in a pinned profile edition."""
import json
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from .models import Audit, Case, CaseEvent, Message, Profile
from .test_api import Lab, BASE, HOTEL, post, command
from .test_intake import General


ALIAS = {"field": "category", "value": "Family", "phrase": "Семейный домик"}


def proposal(phrases):
    return {"action": "rehearse", "revision": 2, "examples": [
        "Семейный   домик", "Семейный домик?", "Семейный домик или другой", "Свяжите с менеджером"],
        "phrases": phrases}


@override_settings(AXON_FIXTURES=True)
class ProfilePhrases(Lab, TestCase):
    def test_nonwriting_simulation_then_save_publish_pin_and_rollback(self):
        before = Profile.objects.get(code="hotel")
        response = post(self.admin, HOTEL, proposal([ALIAS]))
        self.assertEqual(response.status_code, 200, response.content)
        preview = response.json()
        self.assertEqual(preview["results"], [{"before": None, "after": {"category": "Family"}}]
                         + [{"before": None, "after": None}] * 3)
        self.assertNotIn("contact", preview["options"])
        self.assertFalse(CaseEvent.objects.exists() or Message.objects.exists())
        self.assertEqual(Profile.objects.get(pk=before.pk).draft, before.draft)
        self.configure(preview["config"])
        self.assertEqual(Profile.objects.get(pk=before.pk).active.digest, preview["digest"])
        self.send(command("message", text=ALIAS["phrase"]))
        self.assertFalse(Case.objects.get().fields)
        self.open()
        self.assertEqual(post(self.admin, HOTEL, {"action": "rollback", "revision": 4,
                                                 "number": 1}).status_code, 200)
        cmd = command("message", text="  семейный  домик ")
        with patch("axon.workflow.Pending.resolve") as external:
            self.send(cmd)
            self.assertTrue(self.send(cmd)["duplicate"])
            external.assert_not_called()
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"category": "Family"})
        audit = Audit.objects.get(topic="case.command", payload__event=cmd["event_id"])
        self.assertEqual(audit.payload["interpretation"]["provider"], "profile")
        self.open()
        self.send(command("message", text=ALIAS["phrase"]))
        self.assertEqual(self.guest.get(self.path).json()["fields"], {})
        self.assertNotIn("phrases", self.admin.get(HOTEL).json()["config"])

    def test_conflicts_private_and_actions_blocked(self):
        for change in ({"field": "adults"}, {"field": "contact"}, {"field": "price"}, {"field": "consent"},
                       {"value": "Other"}, {"phrase": "оператор"}, {"phrase": "Как добраться"},
                       {"phrase": "да"}, {"phrase": "Не надо"}, {"phrase": "Где вход"},
                       {"phrase": "номер 3"}, {"phrase": "Стандарт.*"}, {"phrase": "Twin"},
                       {"phrase": "твин"}, {"phrase": "Без детей"}, {"phrase": "двое взрослых"},
                       {"phrase": "Цена"}, {"action": "submit"}, {"phrase": "Два"},
                       {"phrase": "FALSE"}, {"phrase": "Возможно"}, {"phrase": "Может"}):
            with self.subTest(change=change):
                self.assertEqual(post(self.admin, HOTEL, proposal([ALIAS | change])).status_code, 400)
        self.assertEqual(post(self.admin, HOTEL, proposal([ALIAS, ALIAS | {"phrase": "семейный  домик"}])
                              ).status_code, 400)
        self.assertEqual(post(self.admin, HOTEL, proposal([ALIAS]) | {"revision": 1}).status_code, 409)
        self.assertEqual(post(self.guest, HOTEL, proposal([])).status_code, 403)

    def test_sports_term_cannot_mint_a_session(self):
        url = BASE + "/profiles/sport"
        candidate = proposal([{"field": "service", "value": "swimming", "phrase": "Бассейн"}])
        trial = post(self.admin, url, candidate).json()
        self.assertEqual(post(self.admin, url, {"action": "save", "config": trial["config"],
                                               "revision": 2}).status_code, 200)
        self.assertEqual(post(self.admin, url, {"action": "publish", "revision": 3}).status_code, 200)
        self.open("sport")
        res = self.send(command("message", text="Бассейн"))
        self.assertIn("kind", res["missing"])
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"service": "swimming"})


class PortableNames(General, TestCase):
    def test_same_contract_for_support_with_a_conditional_step(self):
        cfg = json.loads((Path(__file__).parent / "examples/support.json").read_text("utf-8"))
        cfg["phrases"] = [{"phrase": "Принтер", "field": "problem", "value": "Печать"},
                          {"phrase": "Интернет", "field": "problem", "value": "Сеть"}]
        self.assertEqual(post(self.admin, self.url, {"action": "save", "revision": 2,
                                                     "config": cfg}).status_code, 200)
        self.publish(3)
        self.open("desk")
        self.assertEqual(self.text("Принтер")["missing"], ["devices"])
        self.assertEqual(self.text("2")["missing"], ["model"])
        self.text("Модель: Demo")
        changed = self.text("Интернет")
        self.assertEqual(changed["stage"], "review")
        self.assertEqual(changed["fields"], {"problem": "Сеть", "devices": 2})
