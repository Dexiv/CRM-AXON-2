"""Parity of the draft and published first turn. No success label is inferred."""
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.apps import apps
from django.test import TestCase, override_settings

from .core import openai_provider
from .test_api import Lab, BASE, command, post


@override_settings(AXON_FIXTURES=True)
class FirstTurnParity(Lab, TestCase):
    def test_draft_matches_ordinary_chat_on_synthetic_first_messages(self):
        bank = json.loads((Path(__file__).resolve().parents[1] / "tests/scenarios.json").read_text("utf-8"))
        cases = bank["scenarios"]
        self.now.return_value = datetime.fromisoformat(bank["fixtures"]["shared"]["clock"])
        # Lab's original staff session predates the scenario clock by several weeks.
        self.admin.force_login(self.actor.user)
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": ""}))
        remote = self.enterContext(patch.object(openai_provider, "_post"))
        models = list(apps.get_app_config("axon").get_models())

        def database():
            return {m.__name__: list(m.objects.order_by("pk").values()) for m in models}

        snapshot = database()
        previews = {}
        for case in cases:
            data = {"action": "test_chat", "revision": 2, "messages": case["messages"][:1]}
            url = BASE + "/profiles/" + case["profile"]
            res = post(self.admin, url, data)
            self.assertEqual(res.status_code, 200, case["id"])
            previews[case["id"]] = res.json()["steps"][0]
        self.assertEqual(len(previews), len(cases))
        self.assertEqual(database(), snapshot)
        counts = Counter()
        for case in cases:
            with self.subTest(case=case["id"]):
                profile = case["profile"]
                self.open(profile)
                actual = self.send(command("message", text=case["messages"][0]))
                state = self.guest.get(self.path).json()
                last = state["messages"][-1]
                expected = previews[case["id"]]
                for key in ("mode", "stage", "revision", "fields"):
                    self.assertEqual(expected[key], state[key], key)
                for key in ("reply", "knowledge"):
                    self.assertEqual(expected[key], actual.get(key), key)
                self.assertEqual(expected["missing"], actual.get("missing", []))
                self.assertEqual(expected["notification"], last["body"] if last["author"] == "system" else None)
                offer = actual.get("offer")
                self.assertEqual(expected["calculation"], {k: offer[k] for k in (
                    "total", "currency", "rate_id", "simulation")} if offer else None)
                reason = expected["date_hint"] or (expected["interpretation"] or {}).get("intent", "other")
                counts[profile, reason] += 1
        remote.assert_not_called()
        print(f"First-turn parity: {len(cases)} cases, {len(models)} tables, {dict(counts)}")
