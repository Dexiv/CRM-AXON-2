"""Regression checks at the actual request boundary, without paid API calls."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from .core import chat_privacy, initial_read, model_transport as wire, openai_provider as api
from .test_model_transport import answer, change, packet, response
from .test_reasoning import request


def start():
    return dict(request("Tomorrow, two participants. Белый."), quote_intake=True,
                calendar={"start": "first", "end": "last", "events": {}},
                addressing="normal")


class InitialEstimate(TestCase):
    def test_context_and_errors_keep_full_protocol(self):
        data = start()
        self.assertTrue(initial_read.eligible(data))
        for key, value in (("quote_intake", False), ("asked", ["first"]),
                           ("facts", {"count": 1}), ("origin", "channel"),
                           ("error", "incomplete_read"), ("draft_quote", True),
                           ("recent_guide", "color"), ("single_option", "color"),
                           ("addressing", "awaiting"), ("clarification", {"asked": "?"}),
                           ("calendar", {"window": [1]}), ("calendar", {"package": "a"}),
                           ("comparison", {"recent": "a"}), ("preview_counts", [2])):
            with self.subTest(key=key):
                self.assertFalse(initial_read.eligible(data | {key: value}))

    def test_shorter_instructions_identical_input_schema_and_privacy(self):
        for data in (start(), packet(quote_intake=True, asked=[])):
            for mode in (False, "complete"):
                with self.subTest(mode=mode, calendar="calendar" in data):
                    with patch.object(initial_read, "eligible", return_value=False):
                        full = json.loads(wire._request(data, "test", verification=mode)[0])
                    short = json.loads(wire._request(data, "test", verification=mode)[0])
                    instructions = short.pop("instructions")
                    self.assertLess(len(instructions), len(full.pop("instructions")))
                    self.assertEqual(short, full)
                    self.assertIn(chat_privacy.DRAFT, instructions)
                    if mode:
                        self.assertIn(wire._SCOPE_GUARD, instructions)
                    if "calendar" in data:
                        self.assertIn("@weekend1", instructions)
                        self.assertNotIn("@event.ID", instructions)
                        active = dict(data, calendar=dict(data["calendar"], events={"example": {}}))
                        request = json.loads(wire._request(active, "test", verification=mode)[0])
                        self.assertIn("@event.ID", request["instructions"])

    def test_specialized_review_not_shortened(self):
        for mode in (True, "attest", "omission"):
            with self.subTest(mode=mode):
                with patch.object(initial_read, "guide", side_effect=AssertionError):
                    wire._request(start(), "test", verification=mode)

    def test_private_fields_still_rejected(self):
        data = start()
        data["fields"][0]["private"] = True
        with self.assertRaises(ValueError):
            wire._request(data, "test")

    def test_guide_can_coexist_with_independent_inputs(self):
        data = start() | {"guides": {"color": {"scope": "Available colours", "languages": ["en"]}}}
        body = json.loads(wire._request(data, "test")[0])
        props = body["text"]["format"]["schema"]["properties"]
        self.assertIn("consult", props["intent"]["enum"])
        self.assertIn("color@en", props["ask"]["enum"])
        self.assertIn(wire._GUIDE, body["instructions"])
        self.assertIn(initial_read._PRIMARY, body["instructions"])
        self.assertEqual(json.loads(body["input"])["guides"], data["guides"])

    def test_complete_read_is_blind_and_disagreement_is_not_accepted(self):
        data = packet(text="Белые розы", asked=[], quote_intake=True)
        changes = [change("color", "Белый", "Белые"), change("kind", "Розы", "розы")]
        with patch.dict(os.environ, {"AXON_OPENAI_API_KEY": "fake-only",
                                     "AXON_OPENAI_MODEL": "test-model"}, clear=True), \
                patch.object(api, "_post", return_value=response(answer(changes=changes))) as post:
            self.assertTrue(wire.review(data, changes, complete=True))
            body = json.loads(post.call_args.args[0])
            self.assertIn(initial_read._BLIND, body["instructions"])
            payload = json.loads(body["input"])
            self.assertEqual(payload["fields"], data["fields"])
            self.assertEqual(payload["field_guidance"], data["field_guidance"])
            self.assertFalse(payload.keys() & {"changes", "evidence", "quote_intake", "missing"})
            post.return_value = response(answer("clarify", []))
            self.assertIs(wire.review(data, changes, complete=True), False)
            post.return_value = response(answer(changes=changes))
            wire.review(data | {"origin": "referral"}, changes, complete=True)
            self.assertNotIn(initial_read._BLIND, json.loads(post.call_args.args[0])["instructions"])
