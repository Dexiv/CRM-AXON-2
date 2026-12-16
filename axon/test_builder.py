"""From a blank profile to a version pinned by a real synthetic conversation."""
from unittest.mock import patch

from django.test import TestCase, override_settings

from .models import Profile, Submission
from .test_api import BASE, Lab, command, post
from .test_instructions import example
from .test_rehearsal import inventory


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class NewProfileTests(Lab, TestCase):
    url = BASE + "/builder"

    def create(self):
        result = post(self.admin, self.url, {"title": "Проектная студия"})
        self.assertEqual(result.status_code, 200, result.content)
        self.code = result.json()["code"]
        self.path_builder = self.url + "/" + self.code
        view = self.admin.get(self.path_builder).json()
        self.assertIsNone(view["active"])
        self.assertTrue(view["publishable"])
        self.assertEqual(view["versions"], [])
        self.draft = {k: view[k] for k in ("flow", "settings", "revision")}
        return self.draft["flow"]

    def action(self, action, status=200, **kwargs):
        data = {"revision": self.draft["revision"]} if action in ("publish", "restore") else self.draft
        response = post(self.admin, self.path_builder, {**data, "action": action, **kwargs})
        self.assertEqual(response.status_code, status, response.content)
        if action == "save" and status == 200:
            self.draft["revision"] = response.json()["revision"]
        return response.json()

    def test_create_access_and_invalid_name(self):
        before = inventory()
        self.assertEqual(post(self.guest, self.url, {"title": "Тест"}).status_code, 403)
        for data in ({"title": " "}, {"title": "Тест", "template": "hotel"}, {"title": 42}):
            self.assertEqual(post(self.admin, self.url, data).status_code, 400)
        self.assertEqual(inventory(), before)
        for asset in ("builder.js", "builder.css"):
            response = self.guest.get("/studio-assets/" + asset)
            self.assertEqual(response.status_code, 200)
            self.assertIn("frame-ancestors 'none'", response["Content-Security-Policy"])

    def test_default_instruction_survives_first_publication(self):
        self.create()
        before = inventory()
        trial = self.action("check", facts={}, suggested="")
        self.assertEqual(inventory(), before)
        view = self.action("publish")
        self.assertEqual([v["number"] for v in view["versions"]], [1])
        active = Profile.objects.get(tenant=self.org, code=self.code).active
        self.assertEqual(active.config["assistant"], self.draft["settings"])
        self.assertEqual(trial["asked"], "subject")
        self.open(self.code)
        answer = self.send(command("update", revision=0, fields={"subject": "Проект"}))
        self.assertEqual(answer["stage"], "review")

    def test_open_version_does_not_modify_saved_or_published_data(self):
        flow = self.create()
        first = self.action("publish")
        self.draft["revision"] = first["revision"]
        flow["title"] = "Новая редакция"
        self.action("save")
        second = self.action("publish")
        self.action("restore", 409, number=1)
        self.draft["revision"] = second["revision"]
        before = inventory()
        self.action("restore", 400, number=True)
        self.action("restore", 404, number=3)
        opened = self.action("restore", number=1)
        self.assertEqual(opened["flow"]["title"], "Проектная студия")
        self.assertEqual(self.admin.get(self.path_builder).json(), second)
        self.assertEqual(inventory(), before)
        self.draft.update(opened)
        self.action("save")
        self.assertEqual(self.action("publish")["active"], 3)

    def test_history_cannot_remove_protected_form(self):
        flow = self.create()
        self.draft["revision"] = self.action("publish")["revision"]
        flow["fields"].append(dict(id="phone", type="text", title="Телефон", max_length=60))
        flow["private"].append("phone")
        flow["steps"][0]["fields"].append("phone")
        self.action("save")
        self.assertEqual(self.action("restore", 400, number=1)["detail"], "builder.protected")

    def test_studio_sample_uses_the_same_builder_and_both_routes(self):
        flow = self.create()
        demo = example("jartash_softs.demo")
        for key in flow:
            flow[key] = demo["profile"][key]
        self.draft["settings"] = demo["assistant"]
        for topic in ("Новый проект", "Поддержка"):
            answer = self.action("check", facts=dict(subject="Тест", topic=topic), suggested="")
            self.assertEqual(answer["handoff"], topic == "Поддержка")
            if topic == "Новый проект":
                self.assertEqual(answer["reply"], demo["assistant"]["questions"]["meeting_day"])

    def test_two_routes_and_six_types(self):
        flow = self.create()
        flow["fields"].extend([
            dict(id="service", type="choice", title="Запрос", values=["Консультация", "Расчёт"]),
            dict(id="urgent", type="boolean", title="Срочно"),
            dict(id="count", type="number", title="Количество", min=1, max=50),
            dict(id="due", type="date", title="Срок"),
            dict(id="meeting", type="datetime", title="Время встречи")])
        flow["steps"][0]["fields"].extend(["service", "urgent"])
        flow["steps"].extend([
            dict(id="expert", title="К специалисту", fields=[], action="handoff",
                 when=dict(field="urgent", equals=True)),
            dict(id="details_b", title="Объём", fields=["count", "due"],
                 when=dict(field="service", equals="Расчёт")),
            dict(id="schedule", title="Встреча", fields=["meeting"],
                 when=dict(field="service", equals="Консультация"))])
        sample = dict(subject="Пример", service="Консультация", urgent=True)
        with patch("axon.core.model_transport.propose") as transport:
            trial = self.action("check", facts=sample, suggested="")
            self.assertTrue(trial["handoff"])
            self.assertEqual(trial["step"], "expert")
            trial = self.action("check", facts={**sample, "urgent": False}, suggested="")
            self.assertEqual((trial["step"], trial["asked"]), ("schedule", "meeting"))
            self.action("save")
            self.action("publish")
            self.open(self.code)
            waiting = self.send(command("update", revision=0, fields=sample))
            self.assertEqual((waiting["mode"], waiting["stage"]), ("waiting", "expert"))
            self.send(command("submit", revision=waiting["revision"]), 409)
            self.assertFalse(Submission.objects.exists())
            self.open(self.code)
            fields = dict(sample, urgent=False, service="Расчёт", count=3, due="2027-02-03")
            ready = self.send(command("update", revision=0, fields=fields))
            self.assertEqual(ready["stage"], "review")
            self.send(command("submit", revision=ready["revision"]))
            self.assertEqual(Submission.objects.get().snapshot, fields)
            transport.assert_not_called()

    def test_secure_prompt_precedes_other_public_fields_and_model(self):
        flow = self.create()
        flow["fields"].extend([dict(id="private_line", title="Адрес", type="text", max_length=90),
                               dict(id="notes", title="Детали", type="text", max_length=60)])
        flow["private"] = ["private_line"]
        flow["steps"][0]["fields"] += ["private_line", "notes"]
        self.draft["settings"]["question_order"] = ["notes"]
        self.assertTrue(self.action("check", facts={"subject": "Пример"}, suggested="notes")["secure"])
        self.action("save")
        self.action("publish")
        self.open(self.code)
        reply = self.send(command("update", revision=0, fields={"subject": "Пример"}))
        self.assertIn("форме", reply["reply"])
        with patch("axon.workflow.Turn.model_packet") as packet:
            self.assertEqual(self.send(command("message", text="дом у парка"))["mode"], "waiting")
            packet.assert_not_called()

    def test_unusable_metadata_rejected_locally_without_saving(self):
        flow = self.create()
        flow["fields"] = [dict(id="medium", title="Способ связи", type="choice", values=["Телефон", "Чат"])]
        flow["steps"][0]["fields"] = ["medium"]
        before = inventory()
        with patch("axon.core.openai_provider._post") as network:
            self.assertEqual(self.action("save", 400)["detail"], "model.unsafe_metadata")
            flow["fields"] = [dict(id=f"field_abcdefghijk{i}", title=f"Поле {i}", type="text",
                                   max_length=300) for i in range(100)]
            flow["steps"][0]["fields"] = [f["id"] for f in flow["fields"]]
            self.draft["settings"]["field_guidance"] = {f["id"]: "Пожелания клиента для заявки"
                                                         for f in flow["fields"]}
            self.assertEqual(self.action("save", 400)["detail"], "model.payload")
            network.assert_not_called()
        self.assertEqual(inventory(), before)
