"""§§3.2.1, 3.2.3–4, 3.2.6. The form action follows the verified option, never consent."""
from datetime import timedelta
import json
from pathlib import Path

from django.test import TestCase, override_settings

from . import test_intake73 as previous
from .models import CaseEvent, Operation
from .test_api import STAY, accept, command
from .test_changes34 import LESSON
from .test_guard35 import read
from .test_intake64 import PreviewLab
from .test_model_transport import answer, change, response


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ReviewAction(PreviewLab, TestCase):
    compare = previous.SessionReview.compare

    def check_step(self, result, step, label):
        action = {"step": step, "label": label}
        self.assertEqual(result.get("review_action"), action, result)
        self.assertNotIn(label, result.get("reply", ""))
        self.assertEqual(self.guest.get(self.path).json()["review_action"], action)
        self.assertNotIn("review_action", self.admin.get(self.path).json())
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        self.assertFalse(Operation.objects.exists())

    def prepare(self, result):
        event = command("quote", case_id=result["case_id"], choice_id=result["choice_id"])
        fresh = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        return fresh

    def test_hotel_review_requires_a_current_offer_and_separate_consent(self):
        self.assertNotIn("review_action", self.send(command("quote", fields={"adults": 2})))
        result = self.send(command("quote", fields=STAY))
        self.check_step(result, "review", "Проверить данные заявки")
        self.now.return_value += timedelta(minutes=5)
        self.assertNotIn("review_action", self.guest.get(self.path).json())
        self.send(accept(result["offer"]), 409)
        fresh = self.send(command("quote"))
        self.check_step(fresh, "review", "Проверить данные заявки")
        submit = accept(fresh["offer"])
        self.assertNotIn("review_action", self.send(submit))
        self.assertTrue(self.send(submit)["duplicate"])
        self.assertEqual(Operation.objects.count(), 1)
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)

    def test_hotel_second_option_takes_priority_over_visible_base_price(self):
        fixture = Path(__file__).resolve().parents[1] / "outputs/pilot/profile51-family.json"
        self.configure(json.loads(fixture.read_bytes()))
        self.open()
        base = self.issue(dict(check_in="2026-12-21", check_out="2026-12-23", adults=2,
                               rooms=1, children_ages="6", category="Twin"))
        vote = read("compare_ru", "original", [change("children_ages", "none", "без сына"),
                                               change("check_out", "@N3", "три ночи")])
        self.api.side_effect = [vote, vote] + [read("prefer_ru", "v1")] * 2
        alternative = self.send(command("message", text="А без сына на три ночи, пока сравниваю?"))
        self.check_step(alternative, "prepare", "Пересчитать и открыть форму")
        self.assertEqual(self.guest.get(self.path).json()["offer"], base)
        selected = self.send(command("message", text="Выбираем второй, пока без оформления"))
        self.check_step(selected, "prepare", "Пересчитать и открыть форму")
        self.send(accept(base), 409)
        fresh = self.prepare(selected)
        self.check_step(fresh, "review", "Проверить данные заявки")
        self.assertEqual(fresh["offer"]["total"], "15000.00")

    def test_club_return_to_second_group_then_review_without_submission(self):
        self.publish()
        self.ask("Price for a yoga class for 3?", "en:price", self.options + [change("participants", "3", "3")])
        self.check_step(self.compare(2), "prepare", "Recalculate and open form")
        self.compare(4)
        vote = answer("compare_en", [], "v1")
        self.api.side_effect = [response(dict(vote, voice="en:price")), response(vote),
                                response(answer("unchanged", []))]
        selected = self.send(command("message", text="Back to the second option, please"))
        self.check_step(selected, "prepare", "Recalculate and open form")
        fresh = self.prepare(selected)
        self.check_step(fresh, "review", "Review request details")
        self.assertEqual(fresh["offer"]["calculation"]["quantity"], 2)
        self.send(command("handoff"))
        self.assertNotIn("review_action", self.guest.get(self.path).json())

    def test_localized_preview_disappears_when_group_does_not_fit(self):
        self.publish()
        self.ask("How much for a yoga class?", "en:price", self.options)
        self.ask("Үч киши", "ky", [change("participants", "3", "Үч")])
        state = self.guest.get(self.path).json()
        self.check_step(state, "prepare", "Кайра эсептеп, форманы ачуу")
        self.assertNotIn("review_action", self.compare(5))
        self.assertNotIn("review_action", self.guest.get(self.path).json())

    def test_unavailable_alternative_does_not_promote_the_old_form_on_resume(self):
        self.publish()
        base = self.issue(LESSON)
        vote = read("compare_ru", "original", [change("participants", "5", "5 человек")])
        self.api.side_effect = [vote, vote]
        result = self.send(command("message", text="А на 5 человек?"))
        self.assertNotIn("review_action", result)
        self.assertIn("не могу подтвердить", result["reply"])
        state = self.guest.get(self.path).json()
        self.assertEqual(state["offer"], base)
        self.assertNotIn("review_action", state)
