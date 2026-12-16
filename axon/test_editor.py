"""Profile authoring and preview use no remote model or customer messages."""
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import studio
from .models import Profile, Case, Message, Offer, Audit
from .test_api import BASE, Lab, command, post
from .test_instructions import example
from .test_rehearsal import inventory
from .test_prompt_rehearsal import answer
from .core.questions import review_fields


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class EditorTests(Lab, TestCase):
    path_editor = BASE + "/editor"

    def config(self, code="hotel"):
        return self.admin.get(self.path_editor + "/" + code).json()

    def check(self, data, facts=None, suggestion="", code="hotel", status=200):
        before = inventory()
        with patch("axon.core.model_transport.propose") as model, patch("axon.extensions.sales.options") as pricing:
            result = post(self.admin, self.path_editor + "/" + code, {
                "action": "check", "revision": data["revision"], "settings": data["settings"],
                "facts": facts or {}, "suggested": suggestion})
            model.assert_not_called()
            pricing.assert_not_called()
        self.assertEqual(result.status_code, status, result.content)
        self.assertEqual(inventory(), before)
        return result.json()

    def test_auth_minimal_metadata_and_assets(self):
        staff, _ = self.employee("editor-staff")
        for client in (staff, self.guest):
            for path in (self.path_editor, self.path_editor + "/hotel"):
                self.assertEqual(client.get(path).status_code, 403)
                expected = 405 if path == self.path_editor else 403
                self.assertEqual(post(client, path, {}).status_code, expected)
        self.assertEqual(self.admin.get(self.path_editor).status_code, 200)
        data = self.config()
        self.assertNotIn("contact", {f["id"] for f in data["fields"]})
        self.assertNotIn("catalog", data)
        self.assertNotIn("policy", data)
        for path in ("/studio/lab/", "/studio-assets/editor.js", "/studio-assets/editor.css"):
            response = self.guest.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn("frame-ancestors 'none'", response["Content-Security-Policy"])

    def test_preview_is_simulated_and_excludes_known_and_protected_fields(self):
        data = self.config()
        data["settings"]["questions"]["adults"] = "Сколько будет взрослых?"
        data["settings"]["question_order"] = ["adults", "rooms"]
        result = self.check(data, suggestion="check_in")
        self.assertEqual((result["asked"], result["reply"]), ("adults", "Сколько будет взрослых?"))
        self.assertEqual(self.check(data, {"adults": 1})["asked"], "rooms")
        conflict = self.check(data, {"guest_count": 1, "adults": 3})
        self.assertEqual(conflict["asked"], "guest_count")
        self.check(data, {"contact": "sample"}, status=400)
        self.check(data, suggestion="contact", status=400)
        self.assertTrue(self.config()["published"])
        self.assertFalse(Message.objects.exists())
        self.assertFalse(Offer.objects.exists())

    def test_preview_uses_adapter_validation_before_saying_ready(self):
        data = self.config()
        facts = {"adults": 2, "rooms": 1, "children_ages": "none",
                 "check_in": "2020-01-01", "check_out": "2020-01-03"}
        result = self.check(data, facts)
        self.assertEqual(result["asked"], "check_in")
        self.assertIn("365", result["reply"])
        self.assertIn("check_out", result["pending"])
        self.check(data, {"check_in": False}, status=400)
        result = self.check(self.config("sport"), {"kind": "membership", "session_id": "slot-1"}, code="sport")
        self.assertIn("вид записи", result["reply"])

    def test_conditionals_follow_the_published_process_contract(self):
        data = self.config("sport")
        data["settings"]["question_order"] = ["session_id", "participants"]
        self.assertEqual(self.check(data, code="sport")["asked"], "participants")
        result = self.check(data, {"service": "yoga", "kind": "class"}, code="sport")
        self.assertEqual(result["asked"], "session_id")
        studio.change(self.org, self.actor, "apparel", {"action": "create", "template": "general", "revision": 0})
        studio.change(self.org, self.actor, "apparel",
                      {"action": "save", "revision": 1, "config": example("apparel")})
        data = self.config("apparel")
        data["settings"]["question_order"] = ["fulfillment", "color"]
        self.assertEqual(self.check(data, code="apparel")["asked"], "color")
        facts = {"item": "Худи", "color": "Белый", "quantity": 1, "size": "L", "fulfillment": "Доставка"}
        result = self.check(data, facts, code="apparel")
        self.assertTrue(result["secure"])
        self.assertIsNone(result["asked"])
        self.assertNotIn("shipping_address", str(result))

    def test_save_publish_concurrency_and_unseen_changes(self):
        url = self.path_editor + "/hotel"
        data = self.config()
        settings = data["settings"]
        settings["question_order"] = ["adults"]
        cmd = {"action": "save", "revision": 2, "settings": settings}
        self.assertEqual(post(self.admin, url, cmd | {"policy": {}}).status_code, 400)
        self.assertEqual(post(self.admin, url, cmd).json()["revision"], 3)
        self.assertEqual(post(self.admin, url, cmd).status_code, 409)
        self.check(data, status=409)
        self.assertFalse(self.config()["published"])
        self.assertEqual(post(self.admin, url, {"action": "publish", "revision": 3}).json()["active"], 2)
        profile = Profile.objects.get(code="hotel")
        self.assertEqual(profile.active.config["assistant"]["question_order"], ["adults"])
        self.assertIn("integer_lists", profile.active.config["assistant"])
        self.assertEqual(Case.objects.get().conversation.version.number, 1)
        profile.draft["profile"]["title"] = "Другой профиль"
        profile.save()
        self.assertFalse(self.config()["publishable"])
        self.assertEqual(post(self.admin, url, {"action": "publish", "revision": 4}).status_code, 400)

    def test_invalid_rules_and_shortening(self):
        data = self.config()
        for rules in ({"adults": "shorter_list"}, {"contact": "changed"}, {"rooms": "eval"}, False):
            data["settings"]["review_changes"] = rules
            self.check(data, status=400)
        policy = {"review_changes": {"items": "shorter_list", "style": "changed"},
                  "codes": {"items": ["absent"]}}
        existing = {"items": "1,1", "style": "A"}
        for replacement in ("1", "absent"):
            self.assertEqual(review_fields(policy, existing, {"items": replacement}), ["items"])
        self.assertEqual(review_fields(policy, existing, {"items": "1,3", "style": "A"}), [])
        self.assertEqual(review_fields(policy, existing, {"items": "1,3", "style": "B"}), ["style"])
        self.assertEqual(review_fields(policy, {}, existing), [])

    def test_matching_model_reads_cannot_shorten_protected_list(self):
        self.send(command("quote", fields={"children_ages": "4,9"}))
        change = answer(("children_ages", "5", "5"), ("adults", "2", "2"))
        with patch.dict("os.environ", {"AXON_MODEL_ORGS": str(self.org.pk)}), \
             patch("axon.core.model_transport._invoke", return_value=change):
            result = self.send(command("message", text="Младшему 5 лет, ещё 2 взрослых"))
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(Case.objects.get().fields, {"children_ages": "4,9"})
        trace = Audit.objects.filter(payload__handoff_reason="profile_review").get().payload
        self.assertEqual(trace["review_fields"], ["children_ages"])
        self.assertFalse(Offer.objects.exists())

