import unittest
from datetime import datetime, timezone
from uuid import uuid4

import stand  # noqa: F401  puts the CRM core on the path
from inbox import (PAGE, PREVIEW, actions, channel_kind, display_name, parse_list_query, parse_messages_query,
                   preview)
from queue_view import encode_cursor


class Query(dict):
    """The part of Django's QueryDict the parsers use: one value per key unless given as a list."""

    def getlist(self, key):
        value = self.get(key)
        return [] if value is None else value if isinstance(value, list) else [value]


class Names(unittest.TestCase):
    def test_telegram_guest_shows_the_last_four_digits_only_to_who_may_open_it(self):
        self.assertEqual(display_name("telegram", "555000111222", visible=True), "Гость Telegram …1222")
        self.assertEqual(display_name("telegram", "555000111222", visible=False), "Гость Telegram")

    def test_other_channels(self):
        self.assertEqual(display_name("whatsapp", "996700123456", visible=True), "Гость WhatsApp …3456")
        self.assertEqual(display_name("instagram", "17841400000000001", visible=True), "Гость Instagram …0001")
        self.assertEqual(display_name("web", None, visible=True), "Веб-гость")
        self.assertEqual(display_name("staff", None, visible=True, customer="Айгерим"), "Айгерим")
        self.assertEqual(display_name("staff", None, visible=False, customer="Айгерим"), "Клиент")

    def test_channel_kind(self):
        self.assertEqual(channel_kind("telegram", staff=False), "telegram")
        self.assertEqual(channel_kind(None, staff=False), "web")
        self.assertEqual(channel_kind(None, staff=True), "staff")


class Preview(unittest.TestCase):
    def test_collapses_space_and_bounds_the_length(self):
        self.assertEqual(preview("  Хочу\n\nномер   на двоих "), "Хочу номер на двоих")
        long = preview("а" * 500)
        self.assertEqual((len(long), long[-1]), (PREVIEW, "…"))
        self.assertIsNone(preview(None))


class ListQuery(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(parse_list_query(Query()), {"filter": "all", "limit": PAGE, "cursor": None})

    def test_filters_limit_and_cursor(self):
        when, key = datetime(2026, 12, 25, 10, tzinfo=timezone.utc), uuid4()
        parsed = parse_list_query(Query(filter="mine", limit="5", cursor=encode_cursor(when, key)))
        self.assertEqual(parsed, {"filter": "mine", "limit": 5, "cursor": (when, key)})

    def test_refusals(self):
        for bad in ({"filter": "closed"}, {"limit": "0"}, {"limit": str(PAGE + 1)}, {"limit": "x"}, {"cursor": "x"},
                    {"filter": ["all", "mine"]}, {"q": "x"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_list_query(Query(bad))


class MessagesQuery(unittest.TestCase):
    def test_defaults_and_cursors(self):
        self.assertEqual(parse_messages_query(Query()), {"after": None, "before": None, "limit": 100})
        self.assertEqual(parse_messages_query(Query(after="7")), {"after": 7, "before": None, "limit": 100})
        self.assertEqual(parse_messages_query(Query(before="9", limit="20")), {"after": None, "before": 9, "limit": 20})

    def test_refusals(self):
        for bad in ({"after": "1", "before": "2"}, {"after": "-1"}, {"before": "0"}, {"after": "x"}, {"limit": "101"},
                    {"case_id": "x"}, {"after": ["1", "2"]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_messages_query(Query(bad))


class Actions(unittest.TestCase):
    def test_takeover_only_for_the_administrator_of_an_assistant_led_dialogue(self):
        me = uuid4()
        self.assertTrue(actions(mode="auto", owner=None, me=me, role="admin", closed=False)["can_takeover"])
        self.assertFalse(actions(mode="auto", owner=None, me=me, role="employee", closed=False)["can_takeover"])
        self.assertFalse(actions(mode="auto", owner=None, me=me, role="admin", closed=True)["can_takeover"])

    def test_take_and_reply(self):
        me = uuid4()
        waiting = actions(mode="waiting", owner=None, me=me, role="employee", closed=False)
        self.assertEqual((waiting["can_take"], waiting["can_reply"]), (True, False))
        mine = actions(mode="human", owner=me, me=me, role="employee", closed=False)
        self.assertEqual((mine["can_take"], mine["can_reply"], mine["can_request"]), (False, True, True))
        other = actions(mode="human", owner=uuid4(), me=me, role="admin", closed=False)
        self.assertEqual((other["can_reply"], other["can_request"]), (False, True))
        self.assertFalse(actions(mode="human", owner=me, me=me, role="admin", closed=True)["can_reply"])


if __name__ == "__main__":
    unittest.main()
