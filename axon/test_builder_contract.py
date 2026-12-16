"""Independent HTTP checks for the limited builder and its published behaviour."""
from copy import deepcopy
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import studio
from .models import Case, Offer, Organization, Profile, Submission
from .test_api import BASE, Lab, command, post
from .test_rehearsal import inventory


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class BuilderContractTests(Lab, TestCase):
    base = BASE + "/builder/"

    def setUp(self):
        super().setUp()
        studio.change(self.org, self.actor, "general",
                      {"action": "create", "revision": 0, "template": "general"})
        studio.change(self.org, self.actor, "general", {"action": "publish", "revision": 1})

    def draft(self, code="general"):
        result = self.admin.get(self.base + code)
        self.assertEqual(result.status_code, 200, result.content)
        data = result.json()
        return {k: data[k] for k in ("revision", "flow", "settings")}

    def send_builder(self, code, action, data, status=200):
        response = post(self.admin, self.base + code, {"action": action, **data})
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def snapshot(self, code):
        obj = Profile.objects.get(tenant=self.org, code=code)
        return obj.active_id, obj.draft_revision, obj.draft, inventory()

    def test_admin_only_in_own_organization(self):
        member, _ = self.employee("builder-staff")
        other = Organization.objects.create(name="Other", slug="other")
        original = self.snapshot("general")
        draft = self.draft()
        for client, path in ((self.guest, self.base), (member, self.base),
                             (self.admin, f"/api/{other.slug}/builder/")):
            url = path + "general"
            self.assertEqual(client.get(url).status_code, 403)
            for request in ({"action": "save", **draft},
                            {"action": "check", **draft, "facts": {}, "suggested": ""},
                            {"action": "publish", "revision": draft["revision"]}):
                self.assertEqual(post(client, url, request).status_code, 403)
        self.assertEqual(self.snapshot("general"), original)

    def test_unknown_keys_rejected_at_each_level(self):
        original = self.snapshot("general")
        draft = self.draft()
        for key in ("config", "policy", "permissions"):
            self.send_builder("general", "save", {**draft, key: {}}, 400)
        self.send_builder("general", "publish", draft, 400)
        for section, key in (("flow", "adapter"), ("settings", "integer_lists")):
            changed = deepcopy(draft)
            changed[section][key] = {}
            self.send_builder("general", "save", changed, 400)
        draft["flow"]["steps"][0]["operations"] = ["submit"]
        self.send_builder("general", "save", draft, 400)
        self.assertEqual(self.snapshot("general"), original)

    def test_private_form_preview_never_accepts_or_echoes_private_facts(self):
        original = self.snapshot("general")
        draft = self.draft()
        self.assertIn("phone", draft["flow"]["private"])
        inputs = {**draft, "facts": {"subject": "Проверка", "callback": True}, "suggested": ""}
        with patch("axon.core.model_transport.propose") as model, patch("axon.extensions.sales.options") as rates:
            result = self.send_builder("general", "check", inputs)
            self.assertTrue(result["secure"])
            self.assertIsNone(result["asked"])
            self.send_builder("general", "check", {**inputs, "suggested": "phone"}, 400)
            inputs["facts"]["phone"] = "synthetic_private_marker"
            error = self.send_builder("general", "check", inputs, 400)
            self.assertNotIn("synthetic_private_marker", str(error))
            model.assert_not_called()
            rates.assert_not_called()
        self.assertEqual(self.snapshot("general"), original)

    def test_private_field_and_its_branch_are_locked(self):
        original = self.snapshot("general")
        for change in ("public", "drop", "rename", "capacity", "condition", "unconditional", "move"):
            with self.subTest(change=change):
                draft = self.draft()
                flow = draft["flow"]
                field = next(f for f in flow["fields"] if f["id"] == "phone")
                first, protected = flow["steps"]
                if change == "public":
                    flow["private"].remove("phone")
                elif change == "drop":
                    flow["private"].remove("phone")
                    flow["fields"].remove(field)
                    flow["steps"].remove(protected)
                elif change == "rename":
                    field["title"] = "Другое название"
                elif change == "capacity":
                    field["max_length"] += 1
                elif change == "condition":
                    protected["when"]["equals"] = False
                elif change == "unconditional":
                    protected["when"] = None
                elif change == "move":
                    first["fields"].append("phone")
                    flow["steps"].remove(protected)
                self.send_builder("general", "save", draft, 400)
                self.assertEqual(self.snapshot("general"), original)

    def test_public_ancestor_cannot_disable_private_form(self):
        draft = self.draft()
        flow = draft["flow"]
        flow["fields"].append({"id": "urgent", "title": "Срочно", "type": "boolean"})
        flow["steps"].insert(0, {"id": "priority", "fields": ["urgent"], "when": None})
        # The phone step is untouched. Making callback conditional would allow
        # review without ever choosing whether a call is required.
        flow["steps"][1]["when"] = {"field": "urgent", "equals": True}
        original = self.snapshot("general")
        self.send_builder("general", "save", draft, 400)
        self.assertEqual(self.snapshot("general"), original)

    def test_invalid_public_branches_do_not_mutate_draft(self):
        original = self.snapshot("general")
        for field, value in (("extra", True), ("unknown", True), ("subject", "Тема"),
                             ("callback", 1), ("callback", "false"), ("phone", "x")):
            with self.subTest(field=field, value=value):
                draft = self.draft()
                flow = draft["flow"]
                flow["fields"].append({"id": "extra", "title": "Дополнение", "type": "boolean"})
                flow["steps"].append({"id": "more", "fields": ["extra"],
                                      "when": {"field": field, "equals": value}})
                self.send_builder("general", "save", draft, 400)
                self.send_builder("general", "check", {**draft, "facts": {}, "suggested": ""}, 400)
        self.assertEqual(self.snapshot("general"), original)

    def test_published_branch_blocks_submit_and_prunes_inactive_answer(self):
        draft = self.draft()
        flow = draft["flow"]
        flow["fields"].append({"id": "extra", "title": "Дополнение", "type": "boolean"})
        flow["steps"].append({"id": "more", "fields": ["extra"],
                              "when": {"field": "callback", "equals": False}})
        facts = {"subject": "Пример", "callback": False}
        result = self.send_builder("general", "check", {**draft, "facts": facts, "suggested": ""})
        self.assertEqual(result["asked"], "extra")
        saved = self.send_builder("general", "save", draft)
        self.assertTrue(saved["publishable"])
        self.send_builder("general", "publish", {"revision": saved["revision"]})
        self.open("general")
        step = self.send(command("update", revision=0, fields=facts))
        self.assertEqual((step["stage"], step["missing"]), ("more", ["extra"]))
        self.send(command("submit", revision=step["revision"]), 409)
        ready = self.send(command("update", revision=step["revision"], fields={"extra": False}))
        self.assertEqual(ready["stage"], "review")
        changed = self.send(command("update", revision=ready["revision"], fields={"callback": True}))
        self.assertEqual(changed["missing"], ["phone"])
        self.assertNotIn("extra", changed["fields"])
        self.send(command("submit", revision=ready["revision"]), 409)
        self.send(command("submit", revision=changed["revision"]), 409)
        self.assertFalse(Submission.objects.exists())

    def test_sales_steps_cannot_add_actions_conditions_or_private_questions(self):
        for code in ("hotel", "sport"):
            draft = self.draft(code)
            self.assertEqual(draft["flow"], {"steps": []})
            original = self.snapshot(code)
            key = "rooms" if code == "hotel" else "participants"
            base = {"id": "details", "title": "Детали", "fields": [key]}
            for override in ({"operations": ["request"]}, {"when": None}, {"fields": ["contact"]},
                             {"fields": [key, key]}, {"fields": ["unknown"]}):
                with self.subTest(code=code, override=override):
                    draft["flow"]["steps"] = [{**base, **override}]
                    self.send_builder(code, "save", draft, 400)
            self.assertEqual(self.snapshot(code), original)

    def test_sales_order_pinned_for_old_chat_and_stale_writes_rejected(self):
        draft = self.draft("hotel")
        draft["flow"]["steps"] = [{"id": "party", "title": "Гости", "fields": ["adults"]}]
        result = self.send_builder("hotel", "check", {**draft, "facts": {}, "suggested": "check_in"})
        self.assertEqual(result["asked"], "adults")
        saved = self.send_builder("hotel", "save", draft)
        self.assertFalse(saved["published"])
        before = self.snapshot("hotel")
        for action, data in (("save", draft), ("check", {**draft, "facts": {}, "suggested": ""}),
                             ("publish", {"revision": draft["revision"]})):
            self.assertEqual(self.send_builder("hotel", action, data, 409)["error"], "stale_draft")
        self.assertEqual(self.snapshot("hotel"), before)
        published = self.send_builder("hotel", "publish", {"revision": saved["revision"]})
        self.assertTrue(published["published"])
        old = self.send(command("quote"))
        self.assertEqual(old["version"], 1)
        self.assertIn("заехать", old["reply"])
        self.open("hotel")
        new = self.send(command("quote"))
        self.assertEqual(new["version"], 2)
        self.assertIn("взрослых", new["reply"])
        self.assertIn("check_in", new["missing"])
        self.assertFalse(Offer.objects.exists())
        self.assertEqual(set(Case.objects.values_list("stage", flat=True)), {"intake"})

    def test_external_changes_cannot_be_published_by_builder(self):
        for change in ("catalog", "policy", "assistant", "private_step"):
            with self.subTest(change=change):
                code = "general" if change == "private_step" else "hotel"
                obj = Profile.objects.get(tenant=self.org, code=code)
                config = deepcopy(obj.active.config)
                if change == "catalog":
                    config["catalog"]["ny-package"]["stock"] = 0
                elif change == "policy":
                    config["policy"]["campaigns"][0]["enabled"] = False
                elif change == "assistant":
                    config["assistant"]["integer_lists"]["children_ages"]["max_items"] = 4
                else:
                    config["profile"]["steps"][1]["when"]["equals"] = False
                saved = studio.change(self.org, self.actor, code, {"action": "save",
                                      "revision": obj.draft_revision, "config": config})
                before = self.snapshot(code)
                self.assertFalse(self.admin.get(self.base + code).json()["publishable"])
                self.send_builder(code, "publish", {"revision": saved.draft_revision}, 400)
                self.assertEqual(self.snapshot(code), before)
