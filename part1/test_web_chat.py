import unittest

import stand  # noqa: F401  puts the CRM core on the path
from channel_greeting import DEFAULT_TEXT
from web_chat import DEFAULTS, PROFILES, greeting_for, parse_query


class Query(dict):
    """The part of Django's QueryDict the parser uses: one value per key unless given as a list."""

    def getlist(self, key):
        value = self.get(key)
        return [] if value is None else value if isinstance(value, list) else [value]


class ParseQuery(unittest.TestCase):
    def test_a_known_profile(self):
        for code in ("hotel", "sport"):
            with self.subTest(code=code):
                self.assertEqual(parse_query(Query(profile=code)), code)

    def test_anything_else_is_refused(self):
        for query in (Query(), Query(profile=""), Query(profile="flow_abc"), Query(profile=["hotel", "sport"]),
                      Query(profile="hotel", org="nomad-lab"), Query(profile="HOTEL")):
            with self.subTest(query=query):
                with self.assertRaises(ValueError):
                    parse_query(query)


class Greeting(unittest.TestCase):
    def test_every_profile_has_a_default_that_introduces_an_ai_assistant(self):
        self.assertEqual(set(DEFAULTS), set(PROFILES))
        self.assertEqual(DEFAULTS["hotel"], DEFAULT_TEXT)
        for text in DEFAULTS.values():
            self.assertIn("ИИ-ассистент {организация}", text)

    def test_the_saved_channel_text_wins_over_the_default(self):
        self.assertEqual(greeting_for("hotel", "Привет от {организация}!", "Nomad Lab"), "Привет от Nomad Lab!")
        self.assertEqual(greeting_for("hotel", None, "Nomad Lab"),
                         "Здравствуйте! Я ИИ-ассистент Nomad Lab. Помогу подобрать номер и рассчитать стоимость. "
                         "Чем могу помочь?")
        self.assertIn("занятие", greeting_for("sport", None, "Nomad Lab"))

    def test_braces_stay_as_typed(self):
        self.assertEqual(greeting_for("sport", "{name} и {организация}", "Steppe Hostel"), "{name} и Steppe Hostel")


if __name__ == "__main__":
    unittest.main()
