import unittest
from uuid import uuid4

import stand  # noqa: F401  puts the CRM core on the path
from dialogue_request import message_text, parse, prefill, refusal
from takeover import command_keys, parse as parse_takeover

FIELDS = [{"id": "adults", "type": "number", "min": 1, "max": 10}, {"id": "check_in", "type": "date"},
          {"id": "category", "type": "choice", "values": ["Twin", "Family"]}]


class Parse(unittest.TestCase):
    def test_accepts_facts_comment_and_a_key(self):
        event = str(uuid4())
        self.assertEqual(parse({"facts": {"adults": 2}, "comment": "  ранний заезд ", "event_id": event}),
                         {"facts": {"adults": 2}, "comment": "ранний заезд", "event": event})
        self.assertEqual(parse({"facts": {}, "event_id": event})["comment"], "")

    def test_refusals(self):
        event = str(uuid4())
        for bad in ({"facts": [], "event_id": event}, {"facts": {}}, {"facts": {}, "event_id": "x"},
                    {"facts": {}, "event_id": event, "source": "phone"}, {"facts": {}, "event_id": event, "comment": 5},
                    {"facts": {}, "event_id": event, "comment": "x" * 501}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(bad)


class Prefill(unittest.TestCase):
    def test_keeps_valid_collected_facts_only(self):
        collected = {"adults": 2, "check_in": "2027-01-05", "category": "Villa", "unknown": 1, "nights": "x"}
        self.assertEqual(prefill(FIELDS, collected), {"adults": 2, "check_in": "2027-01-05"})

    def test_nothing_collected(self):
        self.assertEqual(prefill(FIELDS, {}), {})


class Refusal(unittest.TestCase):
    def test_reasons_in_order(self):
        base = dict(mode="human", closed=False, staff=False, channel=True)
        self.assertIsNone(refusal(**base))
        self.assertIsNone(refusal(**{**base, "mode": "waiting"}))
        self.assertEqual(refusal(**{**base, "channel": False}), "not_channel_dialogue")
        self.assertEqual(refusal(**{**base, "closed": True}), "thread_closed")
        self.assertEqual(refusal(**{**base, "staff": True}), "already_staff_intake")
        self.assertEqual(refusal(**{**base, "mode": "auto"}), "assistant_leads")

    def test_message(self):
        self.assertEqual(message_text(3), "Создана заявка №3")


class Takeover(unittest.TestCase):
    def test_one_event_gives_two_stable_distinct_command_keys(self):
        event = str(uuid4())
        first, second = command_keys(event)
        self.assertNotEqual(first, second)
        self.assertEqual(command_keys(event), (first, second))
        self.assertNotEqual(command_keys(str(uuid4())), (first, second))

    def test_parse(self):
        event = str(uuid4())
        self.assertEqual(parse_takeover({"event_id": event}), event)
        for bad in ({}, {"event_id": "x"}, {"event_id": event.upper()}, {"event_id": event, "x": 1}, {"event_id": 5}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_takeover(bad)


if __name__ == "__main__":
    unittest.main()
