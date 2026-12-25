"""Decision boundaries only. No provider calls or generated conversation scores."""
from functools import partial
import json
from unittest import TestCase
from unittest.mock import patch
from .core import model_transport as transport, reasoning, relative
from .test_reasoning import request, change, update


def draft(text):
    return dict(request(text, facts={"first": "2027-01-05", "last": "2027-01-07"}),
                calendar=dict(start="first", end="last", events={}), draft_quote=True)


def candidate(phrase):
    return dict(update(change("last", "@N3", phrase)), intent="compare_duration")


class PreviewBoundary(TestCase):
    def test_only_the_public_draft_is_sent(self):
        packet = draft("three days")
        packet["instructions"] = "unneeded organization text"
        body = json.loads(transport._request(packet, "offline", verification="preview")[0])
        data = json.loads(body["input"])
        self.assertEqual(set(data), {"facts", "text", "fields", "start", "end"})
        self.assertEqual(set(data["facts"]), {"first", "last"})
        self.assertNotIn("unneeded organization text", str(body))
        fields = body["text"]["format"]["schema"]["properties"]
        self.assertNotIn("update", fields["intent"]["enum"])
        self.assertEqual(fields["changes"]["items"]["properties"]["value"], {"type": "integer"})

    def test_explicit_baseline_must_be_verified_and_distinct(self):
        for phrase, old in (("three days", "two"), ("3 days", "2")):
            packet = draft(f"{phrase} instead of {old}")
            proposal = candidate(phrase)
            def review(entries):
                reply = dict(intent="preview", changes=entries, ask="")
                return relative.comparison(packet, proposal, lambda p: relative.preview_result(p, reply))
            item = change("duration", 3, phrase)
            prior = change("previous", 2, old)
            result = review([item, prior])
            self.assertEqual(result.preview_end, "2027-01-08")
            self.assertFalse(result.patch)
            self.assertEqual(packet["facts"]["last"], "2027-01-07")
            for entries in ([item], [item, dict(prior, value=1)], [item, dict(prior, evidence=phrase)],
                            [item, prior, prior], [dict(item, value=True), prior]):
                self.assertFalse(review(entries).preview_end)

    def test_disagreement_on_commitment_is_symmetric(self):
        packet = draft("three days")
        preview = candidate("three days")
        edit = dict(preview, intent="update")
        with patch.object(transport, "_invoke", return_value=preview):
            result = reasoning.interpret(packet, lambda p: edit, priced=True,
                                         verify=partial(transport.review, complete=True, check_coverage=True))
        for item in (result, relative.comparison(packet, preview, lambda p: edit)):
            self.assertEqual(item.intent, "clarify")
            self.assertFalse(item.patch or item.preview_end)

    def test_only_independently_supported_differences_can_be_previewed(self):
        for phrase, role, result_days, end in (
                ("one more day", "increase", 3, "2027-01-08"),
                ("на 1 день короче", "decrease", 1, "2027-01-06")):
            packet = draft(phrase)
            def decide(total, direction=role, operand=1):
                answer = dict(update(change("last", f"@N{total}", phrase)), intent="compare_duration")
                check = dict(intent="preview", ask="", changes=[change(direction, operand, phrase)])
                return relative.comparison(packet, answer, lambda p: relative.preview_result(p, check))
            decision = decide(result_days)
            self.assertEqual(decision.preview_end, end)
            self.assertFalse(decision.patch)
            self.assertEqual(packet["facts"]["last"], "2027-01-07")
            self.assertFalse(decide(2).preview_end)
            self.assertFalse(decide(4, "increase", 2).preview_end)
            self.assertFalse(decide(0, "decrease", 2).preview_end)
            self.assertFalse(decide(3, "decrease").preview_end)

    def test_no_operation_on_ambiguity_or_staff_request(self):
        packet = draft("three days")
        for decision, outcome in (("other", "clarify"), ("staff", "handoff"), ("separate", "handoff")):
            response = dict(intent=decision, changes=[], ask="")
            result = relative.comparison(packet, candidate("three days"),
                                         lambda p: relative.preview_result(p, response))
            self.assertEqual(result.intent, outcome)
            self.assertFalse(result.patch or result.preview_end)

