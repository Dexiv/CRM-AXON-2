"""Regression gates for workflow boundaries, independent of model behavior."""
import os
from datetime import timedelta
from unittest.mock import Mock, patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .lab import assistant
from .intake import IntakeTurn
from .models import Audit, Case, CaseEvent, Conversation, Message
from .test_api import Lab, STAY, command
from .test_assistant import answer, turn
from .test_intake import General
from .test_provider import response
from .test_recovery import Reservations
from .workflow import Pending


class LanguageGuards(TestCase):
    def test_explicit_handoff_and_negation_take_precedence(self):
        provider = Mock()
        for phrase in ("Дайте оператора", "Не хочу говорить с ботом, дайте человека",
                       "Позовите оператора без ожидания", "Не могу оплатить позовите менеджера",
                       "Оператор керек", "Can I talk to a real person?", "Хочу настоящего человека"):
            with self.subTest(phrase=phrase):
                self.assertEqual(turn(phrase, provider).intent, "handoff")
        for phrase in ("Не надо оператора", "Не зовите менеджера", "Оператор, не нужен",
                       "Оператор керек эмес", "I don't want a human"):
            with self.subTest(phrase=phrase):
                self.assertEqual(turn(phrase, provider).intent, "clarify")
        provider.assert_not_called()

    def test_symbols_are_not_counts(self):
        for prefix in ("$", "€", "−", "–", ".", "№", "+", "?", "£"):
            self.assertFalse(turn(prefix + "2", Mock(return_value=answer(span=[1, 2]))).patch)


@override_settings(AXON_FIXTURES=True)
class LocalFirst(Lab, TestCase):
    def test_mixed_date_hint_is_not_a_claim_or_established_fact(self):
        phrase = "На двоих Стандарт с 10 по 11 февраля есть? Сколько?"
        reply = self.send(command("message", text=phrase))
        self.assertIn("10.02–11.02", reply["reply"])
        self.assertIn("годом", reply["reply"])
        self.assertEqual(Case.objects.get().fields, {})
        self.assertNotIn("offer", reply)
        self.send(command("message", text="10.02.2027 — 11.02.2027"))
        self.assertEqual(Case.objects.get().fields, {"check_in": "2027-02-10", "check_out": "2027-02-11"})

    def test_unclear_changes_cannot_carry_old_dates_into_a_fresh_quote(self):
        for change in ("Поменяйте на 10–12 февраля", "с 10 по 12 февраля, без детей",
                       "с 12 по 10 февраля", "01.04.2027 или 02.04.2027"):
            with self.subTest(change=change):
                self.open()
                self.send(command("quote", fields={k: v for k, v in STAY.items() if k != "adults"}))
                self.send(command("message", text=change))
                self.assertNotIn("offer", self.send(command("message", text="2 взрослых")))
                fields = self.guest.get(self.path).json()["fields"]
                self.assertFalse(set(fields) & {"check_in", "check_out"})

    def test_decline_is_not_a_second_miss_or_a_correction(self):
        self.send(command("message", text="Расскажите подробнее?"))
        self.assertEqual(self.send(command("message", text="Не надо оператора"))["mode"], "auto")
        offer = self.issue()
        self.assertEqual(self.send(command("message", text="Не надо оператора"))["mode"], "auto")
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], offer["id"])
        self.assertEqual(self.send(command("message", text="Не надо оператора, изменились даты"))["mode"],
                         "waiting")
    def test_no_cost_for_deterministic_handoff_facts_or_unbound_numbers(self):
        with patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk)}), \
                patch.object(openai_provider, "provide") as external:
            self.send(command("message", text="Нужно 2 номера"))
            self.assertEqual(Case.objects.get().fields, {"rooms": 2})
            self.assertEqual(self.send(command("message", text="2"))["mode"], "auto")
            self.assertEqual(self.send(command("message", text="Позовите оператора"))["mode"], "waiting")
            external.assert_not_called()

    def test_follow_up_question_has_limit_and_success_resets_it(self):
        for phrase in ("Что посоветуете?", "двое взрослых", "Расскажете подробнее?"):
            self.assertEqual(self.send(command("message", text=phrase))["mode"], "auto")
        self.assertEqual(self.send(command("message", text="Не понимаю"))["mode"], "waiting")
        self.assertEqual(Case.objects.get().fields, {"adults": 2})
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload["reason"], "repeated_ambiguity")


class RecoveryAndCosts(Reservations, General, TestCase):
    def test_refusal_preserves_automation_after_a_miss(self):
        self.text("Как это работает?")
        self.assertEqual(self.text("Не надо оператора")["mode"], "auto")
        self.assertEqual(self.text("Тема: Доставка")["missing"], ["callback"])

    def test_timeout_retry_does_not_restart_provider(self):
        chat = self.reserve()
        event = dict(action="message", text="Подскажите условия", event_id=str(chat.pending_input))
        self.now.return_value += timedelta(seconds=60)
        with patch.object(Pending, "resolve") as model:
            self.assertEqual(self.send(event)["mode"], "waiting")
            self.assertTrue(self.send(event)["duplicate"])
            model.assert_not_called()
        self.assertEqual(Message.objects.filter(conversation=chat, author="client").count(), 1)

    def test_rollback_and_handoff_without_transcript_leakage(self):
        with patch.object(IntakeTurn, "on_proposal", side_effect=ValueError("secret details")):
            data = self.text("Тема: Проверка")
        self.assertEqual(data["reason"], "turn_failed")
        self.assertNotIn("secret", str(data))
        self.assertEqual(data["mode"], "waiting")
        self.assertIsNone(Conversation.objects.get(pk=data["id"]).pending_input)

    def test_no_positive_cost_guess_for_unmetered_call(self):
        env = {"AXON_MODEL_ORGS": str(self.org.pk), "AXON_OPENAI_API_KEY": "test",
               "AXON_OPENAI_MODEL": "fixture-model"}
        with patch.dict(os.environ, env), patch.object(openai_provider, "_post",
                return_value=response({"intent": "clarify", "changes": []})) as remote:
            self.text("Как оформить заказ?")
            self.assertEqual(remote.call_count, 1)
        audit = Audit.objects.get(topic="case.command").payload["interpretation"]
        usage = audit["usage"]
        self.assertEqual(usage["calls"], [{"model": "fixture-model", "input_tokens": None, "output_tokens": None}])
        self.assertIsNone(usage["external_cost"])
        self.assertGreaterEqual(usage["elapsed_ms"], 0)
        self.assertNotIn("заказ", str(usage))
