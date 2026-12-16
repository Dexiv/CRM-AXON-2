"""Portable intake API exercised with external data sources disabled."""
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings

from .lab import assistant
from .models import Audit, Case, CaseEvent, Message, Offer, Operation, Submission
from .test_api import BASE, NOW, Lab, command, post


class General(Lab):
    def setUp(self):
        super().setUp()
        self.url = BASE + "/profiles/desk"
        result = post(self.admin, self.url, {"action": "create", "template": "general", "revision": 0})
        self.config = result.json()["config"]
        self.publish(1)
        self.open("desk")

    def publish(self, revision):
        response = post(self.admin, self.url, {"action": "publish", "revision": revision})
        self.assertEqual(response.status_code, 200, response.content)

    def text(self, text):
        return self.send(command("message", text=text))


@override_settings(AXON_FIXTURES=False)
class IntakeTests(General, TestCase):
    def test_correction_prunes_branch_without_losing_subject(self):
        step = self.text("Тема: Доставка; Перезвонить: да")
        self.assertEqual(step["missing"], ["phone"])
        self.assertEqual(step["stage"], "connection")
        ready = self.send(command("update", revision=step["revision"], fields={"phone": "example.invalid"}))
        self.assertEqual(ready["stage"], "review")
        edited = self.text("Исправьте Перезвонить на нет")
        self.assertEqual(edited["fields"], {"subject": "Доставка", "callback": False})
        self.send(command("submit", revision=ready["revision"]), 409)
        submit = command("submit", revision=edited["revision"])
        self.assertEqual(self.send(submit)["stage"], "submitted")
        self.assertTrue(self.send(submit)["duplicate"])
        self.assertEqual(Submission.objects.get().snapshot, edited["fields"])
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())
        self.assertNotIn("offer", self.guest.get(self.path).json())
        self.assertEqual(self.guest.get(self.path).json()["fields"], edited["fields"])

    def test_no_consent_from_text_or_stale_form(self):
        self.send(command("quote"), 403)
        self.send(command("submit", revision=0), 409)
        ready = self.text("Тема: Ремонт; Перезвонить: нет")
        self.assertIn("submit", ready["allowed"])
        unclear = self.text("Да")
        self.assertNotIn("submit", unclear["allowed"])
        self.send(command("submit", revision=unclear["revision"]), 409)
        self.assertEqual(self.text("Просто оформите")["mode"], "waiting")
        self.assertFalse(Submission.objects.exists())
        self.send(command("update", revision=0, fields={"subject": "X"}), 409)

    def test_untrusted_interpreter_cannot_commit_or_respond(self):
        with patch.object(assistant, "local_provider", return_value={
                "intent": "submit", "message": "Всё подтверждено", "price": 1}) as fake:
            response = self.text("Тема: Документы")
        self.assertEqual(response["mode"], "waiting")
        self.assertEqual(fake.call_count, 3)
        self.assertFalse(Submission.objects.exists())
        self.assertFalse(Message.objects.filter(author="assistant").exists())
        self.assertEqual(self.admin.get(self.path).json()["reason"], "invalid_response")

    def test_replay_does_not_call_provider_twice(self):
        event = command("message", text="Тема: Связь")
        with patch.object(assistant, "local_provider", wraps=assistant.local_provider) as model:
            self.assertEqual(self.send(event)["missing"], ["callback"])
            self.assertTrue(self.send(event)["duplicate"])
            self.assertEqual(self.guest.get(self.path).json()["fields"], {"subject": "Связь"})
        self.assertEqual(model.call_count, 1)
        self.assertEqual(Audit.objects.get(topic="case.command").payload["interpretation"]["spans"],
                         {"subject": [6, 11]})

    def test_new_business_only_changes_data_and_pins_open_chat(self):
        example = Path(__file__).parent / "examples" / "support.json"
        save = {"action": "save", "revision": 2, "config": json.loads(example.read_text("utf-8"))}
        self.assertEqual(post(self.admin, self.url, save).status_code, 200)
        check = post(self.admin, self.url, {"action": "preview", "steps": [
            {"problem": "Печать", "devices": 2}, {"problem": "Сеть"}]})
        self.assertEqual([s["stage"] for s in check.json()["steps"]], ["printer", "review"])
        self.assertFalse(CaseEvent.objects.exists())
        self.publish(3)
        self.assertEqual(self.text("Тема: Звонок")["missing"], ["callback"])
        self.open("desk")
        self.assertEqual(self.text("Раздел: Печать")["missing"], ["devices"])
        self.assertEqual(self.text("2")["missing"], ["model"])
        change = self.text("Исправьте Раздел на Сеть")
        self.assertEqual(change["stage"], "review")
        self.assertEqual(change["fields"], {"problem": "Сеть", "devices": 2})
        self.send(command("submit", revision=change["revision"]))
        self.assertEqual(Submission.objects.get().snapshot, change["fields"])

    def test_rejects_forward_reference_or_inactive_private_field(self):
        self.config["profile"]["steps"].reverse()
        save = {"action": "save", "revision": 2, "config": self.config}
        self.assertEqual(post(self.admin, self.url, save).status_code, 400)
        self.send(command("update", revision=0, fields={"phone": "ignored"}), 400)
        self.assertFalse(CaseEvent.objects.exists())

    def test_extension_uses_same_interpreter_without_implicit_consent(self):
        with self.settings(AXON_FIXTURES=True):
            self.open("sport")
            data = self.text("Услуга: yoga; Вид услуги: membership; Число участников: 2")
            self.assertEqual(data["stage"], "offered")
            self.assertEqual(data["offer"]["total"], "6000.00")
            self.assertFalse(Operation.objects.exists())


@override_settings(AXON_FIXTURES=False)
class InterruptedTurnTests(General, TransactionTestCase):
    def test_another_command_cannot_take_an_inflight_message_id(self):
        event = command("message", text="Тема: Доставка")
        real = assistant.local_provider
        outcomes = []

        def interrupt(context):
            collision = {"action": "handoff", "event_id": event["event_id"]}
            outcomes.append(self.send(collision, 409)["error"])
            self.send(command("handoff"))
            return real(context)

        with patch.object(assistant, "local_provider", interrupt):
            result = self.send(event)
        self.assertEqual(outcomes, ["event_collision"])
        self.assertEqual(result["mode"], "waiting")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertFalse(Message.objects.filter(author="assistant").exists())

    def test_late_result_triggers_handoff_instead_of_applying(self):
        real = assistant.local_provider

        def too_late(context):
            self.now.return_value = NOW + timedelta(seconds=61)
            return real(context)

        with patch.object(assistant, "local_provider", too_late):
            result = self.text("Тема: Доставка")
        self.assertEqual(result["mode"], "waiting")
        self.assertFalse(result["interpreting"])
        self.assertEqual(self.admin.get(self.path).json()["reason"], "interpretation_timeout")
        self.assertFalse(Message.objects.filter(author="assistant").exists())

    def test_fresh_edit_wins_while_interpretation_runs_outside_transaction(self):
        real = assistant.local_provider
        observed = []

        def delay(context):
            observed.append(connection.in_atomic_block)
            self.send(command("update", revision=0, fields={"subject": "Актуальная тема"}))
            return real(context)

        with patch.object(assistant, "local_provider", delay):
            self.send(command("message", text="Тема: Старый ответ"), 409)
        self.assertEqual(observed, [False])
        self.assertEqual(self.guest.get(self.path).json()["fields"], {"subject": "Актуальная тема"})
        self.assertEqual(Message.objects.filter(body="Тема: Старый ответ").count(), 1)
        self.send(command("update", revision=0, fields={"subject": "Неверно"}), 409)

    def test_inflight_correction_blocks_earlier_confirmation(self):
        ready = self.text("Тема: Доставка; Перезвонить: нет")
        real = assistant.local_provider
        observations = []

        def delay(context):
            visible = self.guest.get(self.path).json()
            response = self.send(command("submit", revision=ready["revision"]), 409)
            observations.append((visible["interpreting"], "submit" in visible["allowed"], response["error"]))
            return real(context)

        with patch.object(assistant, "local_provider", delay):
            reply = self.text("Исправьте Перезвонить на да")
        self.assertEqual(observations, [(True, False, "interpretation_pending")])
        self.assertEqual(reply["missing"], ["phone"])
        self.assertFalse(reply["interpreting"])
        self.assertFalse(Submission.objects.exists())
        self.send(command("submit", revision=ready["revision"]), 409)

    def test_staff_takes_over_before_return_from_provider(self):
        real = assistant.local_provider

        def delay(context):
            self.send(command("handoff"))
            self.send(command("take"), client=self.admin)
            return real(context)

        with patch.object(assistant, "local_provider", delay):
            result = self.text("Тема: Запрос")
        self.assertEqual(result["mode"], "human")
        self.assertFalse(Message.objects.filter(author="assistant").exists())
        self.assertEqual(Case.objects.get(conversation__mode="human").fields, {})
        self.assertTrue(Message.objects.filter(body="Тема: Запрос", author="client").exists())

