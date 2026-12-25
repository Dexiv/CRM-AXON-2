import unittest
from types import SimpleNamespace

import stand  # noqa: F401  puts the CRM core on the path
from channel_greeting import CHANGES, DEFAULT_TEXT, LIMIT, PLACEHOLDER, change_allowed, clean_greeting, eligible, is_start, render


def item(**over):
    base = dict(state="queued", case_id=None, thread_id=None, kind="message", refs=[], group_head_id=None, public=False, body="/start")
    return SimpleNamespace(**{**base, **over})


class Start(unittest.TestCase):
    def test_start_with_and_without_a_payload(self):
        for text in ("/start", "/start ", " /start", "/start promo_2027", "/start@NomadBot", "/start@NomadBot abc-1"):
            with self.subTest(text=text):
                self.assertTrue(is_start(text))

    def test_other_texts_go_to_the_assistant(self):
        for text in ("", "start", "/started", "/start two words", "/start " + "a" * 65, "/help",
                     "привет /start", "/start\nещё", "/START", None, 5):
            with self.subTest(text=text):
                self.assertFalse(is_start(text))


class Eligible(unittest.TestCase):
    def test_only_a_fresh_private_plain_message(self):
        self.assertTrue(eligible(item()))
        for change in ({"state": "processing"}, {"case_id": "x"}, {"thread_id": "x"}, {"kind": "story"}, {"refs": [{"kind": "message"}]},
                       {"group_head_id": "x"}, {"public": True}, {"body": "Хочу номер"}):
            with self.subTest(change=change):
                self.assertFalse(eligible(item(**change)))


class Text(unittest.TestCase):
    def test_default_introduces_an_ai_assistant_and_names_the_organization(self):
        self.assertIn(PLACEHOLDER, DEFAULT_TEXT)
        self.assertIn("ИИ-ассистент", DEFAULT_TEXT)
        self.assertEqual(render(DEFAULT_TEXT, "Nomad Lab"),
                         "Здравствуйте! Я ИИ-ассистент Nomad Lab. Помогу подобрать номер и рассчитать стоимость. "
                         "Чем могу помочь?")

    def test_render_replaces_only_the_placeholder(self):
        self.assertEqual(render("{организация} и {организация} {x} {0}", "A"), "A и A {x} {0}")

    def test_render_bounds_a_long_organization_name(self):
        self.assertLessEqual(len(render("x" * LIMIT + PLACEHOLDER, "y" * 5000)), 4096)

    def test_clean_keeps_line_breaks_and_strips(self):
        self.assertEqual(clean_greeting("  Привет!\nЧем помочь?  "), "Привет!\nЧем помочь?")

    def test_clean_refuses_bad_text(self):
        for bad in ("", "   ", "x" * (LIMIT + 1), "a\x00b", "a\x07b", None, 5, ["x"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_greeting(bad)

    def test_changes_are_bounded_and_must_change_something(self):
        change_allowed("Новый", "Старый", 0)
        with self.assertRaises(Exception) as same:
            change_allowed("Тот же", "Тот же", 0)
        self.assertEqual(str(same.exception), "greeting_unchanged")
        with self.assertRaises(Exception) as limit:
            change_allowed("Новый", "Старый", CHANGES)
        self.assertEqual(str(limit.exception), "greeting_limit")


if __name__ == "__main__":
    unittest.main()
