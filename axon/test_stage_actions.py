"""A configured handoff is a required step, even with a complete intake form."""
from dataclasses import replace

from django.test import SimpleTestCase, TestCase, override_settings

from .core import process
from .core.common import Conflict
from .models import Audit, CaseEvent, Message, Outbox, Submission
from .test_api import command, post
from .test_intake import General
from .test_prompt_rehearsal import answer


def staged():
    config = process.template("general", "desk")
    steps = config["profile"]["steps"]
    steps[0].update(title="Описание запроса", action="collect")
    steps[1]["when"] = None
    steps.insert(1, {"id": "operator", "title": "Передача сотруднику", "fields": [],
                     "action": "handoff", "when": {"field": "callback", "equals": True}})
    return config


ALL = {"subject": "Доставка", "callback": True, "phone": "example.invalid"}


class StageValidation(SimpleTestCase):
    def test_optional_labels_and_default_collect(self):
        process.validate("desk", process.template("general", "desk"))
        config = staged()
        config["profile"]["steps"][1].pop("title")
        process.validate("desk", config)

    def test_only_valid_labels_actions_and_prior_public_conditions(self):
        for change in ({"action": "submit"}, {"action": []}, {"action": None},
                       {"action": "collect"}, {"fields": ["phone"]}, {"title": " "},
                       {"title": "a" * 81}, {"title": "<html>"}, {"script": "change"},
                       {"when": None}, {"when": {"field": "callback", "equals": 1}},
                       {"when": {"field": "phone", "equals": "test"}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                config = staged()
                config["profile"]["steps"][1].update(change)
                process.validate("desk", config)
        config = staged()
        config["profile"]["private"].append("callback")
        with self.assertRaises(ValueError):
            process.validate("desk", config)
        config = staged()
        steps = config["profile"]["steps"]
        steps.insert(0, steps.pop(1))
        with self.assertRaises(ValueError):
            process.validate("desk", config)

    def test_same_condition_and_exhausted_choices_are_unreachable(self):
        config = staged()
        steps = config["profile"]["steps"]
        steps[-1]["when"] = steps[1]["when"]
        with self.assertRaisesRegex(ValueError, "unreachable"):
            process.validate("desk", config)
        steps[-1]["when"] = None
        steps.insert(2, dict(steps[1], id="alternative", when={"field": "callback", "equals": False}))
        with self.assertRaisesRegex(ValueError, "unreachable"):
            process.validate("desk", config)

    def test_nested_condition_implies_parent_branch(self):
        config = staged()
        profile = config["profile"]
        profile["fields"].append({"id": "topic", "type": "choice", "title": "Отдел",
                                  "values": ["Отель", "Спорт"]})
        steps = profile["steps"]
        steps.insert(1, {"id": "choose", "fields": ["topic"], "when": steps[1]["when"]})
        steps[-1]["when"] = {"field": "topic", "equals": "Спорт"}
        with self.assertRaisesRegex(ValueError, "unreachable"):
            process.validate("desk", config)
        steps[2]["when"] = {"field": "topic", "equals": "Отель"}
        process.validate("desk", config)

    def test_first_incomplete_step_precedes_transfer_and_submit_cannot_skip_it(self):
        profile = staged()["profile"]
        partial = process.advance(profile, process.start(profile), "fields", {"callback": True})
        self.assertEqual(process.next_step(profile, partial)["missing"], ["subject"])
        stop = process.advance(profile, partial, "fields", ALL)
        self.assertEqual(process.next_step(profile, stop), {"allowed": ["handoff"], "missing": []})
        with self.assertRaises(Conflict):
            process.advance(profile, stop, "fields", {"callback": False})
        with self.assertRaises(Conflict):
            process.advance(profile, stop, "submit", {})
        with self.assertRaises(Conflict):
            process.advance(profile, replace(stop, stage="review"), "submit", {})


@override_settings(AXON_FIXTURES=False, AXON_SIMULATOR=False)
class StageFlow(General, TestCase):
    def setUp(self):
        super().setUp()
        self.old = self.path, self.guest
        response = post(self.admin, self.url, {"action": "save", "revision": 2, "config": staged()})
        self.assertEqual(response.status_code, 200, response.content)
        self.publish(3)
        self.open("desk")

    def test_one_atomic_command_records_transfer_and_staff_can_take_over(self):
        update = command("update", revision=0, fields=ALL)
        result = self.send(update)
        self.assertEqual((result["stage"], result["mode"], result["revision"]), ("operator", "waiting", 2))
        self.assertEqual((result["allowed"], result["missing"]), ([], []))
        self.assertNotIn("reply", result)
        self.assertTrue(self.send(update)["duplicate"])
        self.assertEqual(self.admin.get(self.path).json()["reason"], "stage_handoff")
        self.assertEqual(Audit.objects.get(topic="case.command").payload["handoff_reason"], "stage_handoff")
        self.send(command("submit", revision=2), 409)
        self.send(command("update", revision=2, fields={"callback": False}), 409)
        self.assertEqual(self.send(command("take"), client=self.admin)["mode"], "human")
        self.assertEqual(self.guest.get(self.path).json()["allowed"], [])
        self.assertEqual(list(CaseEvent.objects.order_by("seq").values_list("kind", flat=True)),
                         ["fields", "handoff", "take"])
        self.assertEqual(Message.objects.filter(author="system").count(), 2)
        self.assertFalse(Message.objects.filter(author="assistant").exists())
        self.assertFalse(Outbox.objects.filter(topic="assistant.send").exists())
        self.assertFalse(Submission.objects.exists())

    def test_nonmatching_branch_and_pinned_previous_version(self):
        result = self.send(command("update", revision=0, fields={**ALL, "callback": False}))
        self.assertIn("submit", result["allowed"])
        self.assertEqual(self.send(command("submit", revision=1))["stage"], "submitted")
        self.path, self.guest = self.old
        self.assertEqual(self.send(command("update", revision=0, fields=ALL))["stage"], "review")

    def test_correction_replaces_ready_state_with_transfer(self):
        result = self.send(command("update", revision=0, fields={**ALL, "callback": False}))
        self.assertEqual(result["stage"], "review")
        transfer = self.send(command("update", revision=1, fields={"callback": True}))
        self.assertEqual((transfer["stage"], transfer["mode"]), ("operator", "waiting"))
        self.send(command("submit", revision=1), 409)
        self.assertFalse(Submission.objects.exists())

    def test_preview_and_scripted_message_stop_without_dispatch(self):
        preview = post(self.admin, self.url, {"action": "preview", "steps": [ALL, {"callback": False}]})
        self.assertEqual(preview.json()["steps"], [{"stage": "operator", "mode": "waiting",
            "reason": "stage_handoff", "allowed": [], "missing": []}])
        trial = post(self.admin, self.url, {"action": "test_chat", "revision": 4,
            "messages": ["Доставка, перезвоните", "Спасибо"],
            "proposals": [answer(("subject", "Доставка", "Доставка"),
                                 ("callback", "true", "перезвоните")), answer(intent="acknowledge")]})
        self.assertEqual(trial.status_code, 200, trial.content)
        step, = trial.json()["steps"]
        self.assertEqual((step["stage"], step["mode"], step["reason"]), ("operator", "waiting", "stage_handoff"))
        self.assertIsNone(step["reply"])
        self.assertEqual(trial.json()["skipped"], 1)
        self.assertFalse(CaseEvent.objects.exists())
        self.assertFalse(Message.objects.exists())
