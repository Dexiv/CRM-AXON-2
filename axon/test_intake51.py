"""Offline contract tests for validation boundaries, no provider or client emulation."""
from functools import partial
from unittest import TestCase
from unittest.mock import patch

from django.test import override_settings

from . import supply
from .core import model_transport, reasoning
from .extensions import sales
from .test_integer_lists import sample, proposed
from .test_reasoning import change, request, update


class IntakeContracts(TestCase):
    def test_comparison_never_carries_an_edit(self):
        data = request("one night", facts={"first": "2027-01-05", "last": "2027-01-07"})
        data.update(calendar=dict(start="first", end="last", events={}), draft_quote=True)
        query = dict(update(change("last", "@N1", "one night")), intent="compare_duration")
        def compare(check):
            return reasoning.interpret(data, lambda _: query, priced=True, verify_consult=lambda _: check)
        result = compare(query)
        self.assertEqual(result.preview_end, "2027-01-06")
        self.assertEqual(result.patch, {})
        self.assertEqual(result.intent, "clarify")
        self.assertEqual(data["facts"]["last"], "2027-01-07")
        data["text"] = "one night? Same group."
        self.assertEqual(compare(query).preview_end, "2027-01-06")
        data["text"] = "one night instead of two. Recalculate please."
        self.assertEqual(reasoning.checked(data, dict(query, intent="update"), 1).patch["last"], "@N1")
        data["text"] = "one night or three?"
        with self.assertRaises(ValueError):
            reasoning.checked(data, dict(query, intent="update"), 1)
        data["text"] = "one night? Or two nights?"
        self.assertFalse(compare(query).preview_end)
        data["text"] = "one night"
        def outage(_):
            raise ValueError("provider_unavailable")
        failed = reasoning.interpret(data, lambda _: query, priced=True, verify_consult=outage)
        self.assertEqual(failed.intent, "handoff")
        self.assertFalse(failed.patch or failed.preview_end)
        for check in (dict(query, intent="update"), dict(query, changes=[]),
                      dict(query, changes=[change("last", "@N3", "one night")])):
            self.assertFalse(compare(check).preview_end)
        for token in ("@open", "@D1", "@W0.5"):
            with self.assertRaises(ValueError):
                reasoning.checked(data, update(change("first", token, "one night")), 1)

    def test_date_suggestion_is_not_a_command(self):
        packet = request("tomorrow for two nights")
        packet["calendar"] = {"start": "first", "end": "last", "weekend": [6, 7]}
        answer = update(change("first", "@D1", "tomorrow"), change("last", "@N2", "two nights"))
        result = reasoning.checked(packet, dict(answer, ask="note"), 1)
        self.assertFalse(result.ask)
        self.assertEqual(result.patch, {"first": "@D1", "last": "@N2"})
        for key in ("undeclared", "first", "last"):
            with self.assertRaises(ValueError):
                reasoning.checked(packet, dict(answer, ask=key), 1)
        with self.assertRaises(ValueError):
            reasoning.checked(packet, update(answer["changes"][0], ask="last"), 1)

    def test_single_attribute_requires_independent_support(self):
        packet = sample("Один, ему шесть лет", asked=["note"])
        answer = proposed("6", "шесть лет")
        self.assertFalse(reasoning.interpret(packet, lambda _: answer).patch)
        roles = dict(intent="complete", ask="", changes=[change("count", 1, "Один"), change("item", 6, "шесть")])
        def read(data, verdict):
            return reasoning.interpret(data, lambda _: answer, attribute_reader=lambda _: verdict).patch
        self.assertEqual(read(packet, roles), {"note": "6"})
        self.assertEqual(read(sample("Ему шесть лет — Один", asked=["note"]), roles), {"note": "6"})
        self.assertFalse(read(packet, dict(roles, changes=roles["changes"][1:])))
        self.assertFalse(read(packet, dict(roles, intent="uncertain")))
        self.assertFalse(read(packet, dict(roles, changes=[change("count", True, "Один"), change("item", 6, "шесть")])))
        self.assertFalse(read(packet, dict(roles, changes=[change("count", 1, "Один"), change("item", 1, "Один")])))
        self.assertFalse(read(sample("Один, ему шесть лет или семь", asked=["note"]), roles))
        self.assertFalse(read(sample("Один, ему шесть лет", asked=["note"], facts={"note": "8"}), roles))
        for text in ("Два, ему шесть лет", "Один, ему пять или шесть лет",
                     "Один, ему шесть лет?", "Один, ему шесть лет или семь"):
            with self.assertRaises(ValueError):
                reasoning.checked(sample(text, asked=["note"]), answer, 1)

    def test_only_blind_repair_of_an_omission(self):
        data = request("два участника, Синий, записка")
        data["quote_intake"] = True
        count = change("count", "2", "два участника")
        known = [change("color", "Синий", "Синий"), change("note", "записка", "записка")]
        first = update(count, *known)
        for reread, accepted in ((first, True), (update(*known), False),
                                 (update(dict(count, value="3"), *known), False)):
            with patch.object(model_transport, "_invoke", side_effect=[update(*known), reread]) as invoke:
                result = reasoning.interpret(data, lambda _: first, priced=True, verify=partial(
                    model_transport.review, complete=True, check_coverage=True))
            self.assertEqual(invoke.call_count, 2)
            self.assertEqual(bool(result.patch), accepted)
            self.assertEqual(invoke.call_args.args[0]["facts"], {})
            self.assertNotIn("changes", invoke.call_args.args[0])
        with patch.object(model_transport, "_invoke", side_effect=[first, first]):
            enriched = reasoning.interpret(data, lambda _: update(*known), priced=True, verify=partial(
                model_transport.review, complete=True, check_coverage=True))
        self.assertEqual(enriched.patch["count"], 2)

    def test_transaction_limit_preserves_supported_attribute_only(self):
        data = sample("Шесть. Только расчёт.", asked=["note"])
        def interpret(number):
            return reasoning.interpret(data, lambda _: proposed("6", "Шесть"),
                attribute_reader=lambda _: dict(intent="estimate_only", ask="",
                                                changes=[change("item", number, "Шесть")]))
        result = interpret(6)
        self.assertTrue(result.estimate_only)
        self.assertEqual(result.patch, {"note": "6"})
        self.assertFalse(interpret(7).patch)

    def test_verifier_wire_has_no_guess_or_history(self):
        import json
        from .core import attribute_review
        data = sample("single detail", asked=["note"], facts={"count": 4})
        wire = json.loads(model_transport._request(data, "offline", verification=attribute_review.READ)[0])
        payload = json.loads(wire["input"])
        self.assertEqual(set(payload), {"fields", "text", "guidance"})
        self.assertEqual([f["id"] for f in payload["fields"]], ["note"])
        roles = wire["text"]["format"]["schema"]["properties"]["changes"]["items"]["properties"]
        self.assertEqual(roles["value"], {"type": "integer"})

    @override_settings(AXON_FIXTURES=True)
    def test_preview_has_no_selection_and_respects_supply(self):
        config = sales.template("sport", "sport")
        config["catalog"] = supply.fixtures("sport")
        facts = dict(service="yoga", kind="class", participants=3)
        def preview():
            return sales.session_preview(config, facts, "2026-12-20")
        self.assertEqual(preview()[0][2]["total"], "1500.00")
        self.assertNotIn("session_id", facts)
        field = next(f for f in config["profile"]["fields"] if f["id"] == "session_id")
        field["required"].append("search")
        self.assertEqual(preview(), [])
        field["required"].remove("search")
        with override_settings(AXON_FIXTURES=False):
            self.assertEqual(preview(), [])
        config["catalog"]["yoga-class"]["stock"] = 2
        self.assertEqual(preview(), [])

