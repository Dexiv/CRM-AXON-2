"""§3.2.1, §3.2.3 and §3.2.6. Locale affects only presentation."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from .extensions.question_voice import question, notice, recap_text


def example(name, language):
    path = Path(__file__).parent / "examples" / (name + ".assistant.json")
    config = {"assistant": json.loads(path.read_bytes())}
    return SimpleNamespace(
        profile={"adapter": "exely" if name == "hotel" else name},
        chat=SimpleNamespace(version=SimpleNamespace(config=config)),
        reply_language=language, pending_dates=(),
    )


class QuestionVoice(TestCase):
    def test_hotel_pending_year_is_not_a_new_arrival_question(self):
        turn = example("hotel", "en")
        self.assertIn("check in", question(turn, "check_in", ""))
        turn.pending_dates = ("check_in",)
        self.assertEqual(question(turn, "check_in", ""), "Which year do you mean?")
        turn.reply_language = "ky"
        self.assertEqual(question(turn, "check_in", ""), "Кайсы жылды айтып жатасыз?")
        self.assertEqual(turn.pending_dates, ("check_in",))

    def test_family_age_and_recap_keep_dates_and_no_profile_mutation(self):
        turn = example("hotel", "ky")
        questions = turn.chat.version.config["assistant"]["questions"]
        questions["children_ages"] = "Подскажите, пожалуйста, сколько лет ребёнку?"
        snapshot = deepcopy(turn)
        age = question(turn, "children_ages", "")
        self.assertEqual(age, "Балаңыз канча жашта?")
        self.assertEqual(recap_text(turn, "02.05", "04.05", age), "Анда 02.05 – 04.05. " + age)
        self.assertEqual(snapshot, turn)
        turn.reply_language = "en"
        self.assertEqual(question(turn, "children_ages", ""), "How old is your child?")

    def test_sport_changes_language_without_changing_field(self):
        turn = example("sport", "ky")
        self.assertEqual(question(turn, "participants", ""), "Канча киши катышат?")
        turn.reply_language = "en"
        self.assertEqual(question(turn, "participants", ""), "How many people will be attending?")
        self.assertEqual(question(turn, "service", "Уточните, пожалуйста, «Услуга»."),
                         "Which activity are you interested in?")
        self.assertIn("membership", question(turn, "kind", ""))
        turn.reply_language = "ru"
        self.assertEqual(question(turn, "participants", ""), "Сколько человек планирует прийти?")

    def test_custom_questions_and_unknown_adapter_remain_verbatim(self):
        turn = example("sport", "en")
        custom = "How many registered members will attend the workshop?"
        turn.chat.version.config["assistant"]["questions"]["participants"] = custom
        self.assertEqual(question(turn, "participants", ""), custom)
        turn.profile["adapter"] = "custom"
        self.assertEqual(question(turn, "service", "Уточните, пожалуйста, «Услуга»."),
                         "Уточните, пожалуйста, «Услуга».")
        self.assertEqual(question(turn, "other", "What size?"), "What size?")

    def test_secure_prompt_includes_prohibition(self):
        turn = example("hotel", "en")
        self.assertIn("Don’t send", notice(turn, "secure", ""))
        turn.reply_language = "ky"
        self.assertIn("чатка жибербеңиз", notice(turn, "secure", ""))
        turn.reply_language = "other"
        self.assertEqual(notice(turn, "secure", "Безопасная форма"), "Безопасная форма")

    def test_friendly_russian_fallback_never_replaces_published_text(self):
        turn = example("hotel", "ru")
        prompts = turn.chat.version.config["assistant"]["questions"]
        prompts.pop("rooms", None)
        old = "Уточните, пожалуйста, «Номера»."
        self.assertEqual(question(turn, "rooms", old), "Сколько номеров вам нужно?")
        for custom in ("Сколько комнат вам подготовить?", old):
            prompts["rooms"] = custom
            self.assertEqual(question(turn, "rooms", old), custom)
        sport = example("sport", "ru")
        self.assertEqual(question(sport, "service", "Уточните, пожалуйста, «Услуга»."),
                         "Какое занятие вас интересует?")
