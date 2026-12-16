"""Withdrawal proposals through the real validators and offline provider envelopes."""
from copy import deepcopy
from datetime import date
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from architecture.profiles.validator import load_profile
from tools import other_models
from . import test_other_models as fixtures
from .core import model_transport as transport, openai_provider as api, reasoning
from .test_integer_lists import sample
from .test_model_transport import answer, change, response
from .test_reasoning import request


REMOVE = change("category", None, "Категория больше не важна")
ROOMS = change("rooms", "2", "2 номера")
ADULTS = change("adults", "3", "3 взрослых")


def hotel(text=REMOVE["evidence"], **overrides):
    context = {
        "fields": [
            {"id": "category", "type": "choice", "title": "Категория", "values": ["Twin", "Double"]},
            {"id": "rooms", "type": "number", "title": "Номера", "min": 1, "max": 10},
            {"id": "adults", "type": "number", "title": "Взрослые", "min": 1, "max": 20},
            {"id": "note", "type": "text", "title": "Комментарий", "max_length": 40},
            {"id": "internal", "type": "text", "title": "Пометка", "max_length": 40},
            {"id": "price", "type": "number", "title": "Цена", "min": 1, "max": 10000},
        ],
        "private": {"internal"}, "missing": ["adults"], "asked": [],
        "facts": {"category": "Twin", "rooms": 1, "internal": "never-export", "price": 5000},
    } | overrides
    return reasoning.packet(text, context, {}, date(2026, 12, 15), {})


class WithdrawalContract(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "AXON_OPENAI_API_KEY": "fixture-only", "AXON_OPENAI_MODEL": "test-model",
            "AXON_PILOT_QWEN_WORKSPACE": "ws-test",
        }, clear=True))
        self.post = self.enterContext(patch.object(api, "_post"))

    def interpret(self, data, *responses, priced=False):
        self.post.reset_mock()
        self.post.side_effect = [response(r) if isinstance(r, dict) else r for r in responses]
        verifier = transport.verify_priced if priced else transport.verify
        return reasoning.interpret(data, transport.propose, verify=verifier, priced=priced)

    def test_mixed_withdrawal_rechecks_replacement_and_new_fact_even_in_a_draft(self):
        data = hotel("🏨 Категория больше не важна, теперь 2 номера и 3 взрослых.")
        before = deepcopy(data)
        changes = [REMOVE, ROOMS, ADULTS]
        for priced in (False, True):
            with self.subTest(priced=priced):
                result = self.interpret(data, answer(changes=changes), answer(changes=changes[::-1]),
                                        priced=priced)
                self.assertEqual(result.patch, {"category": None, "rooms": 2, "adults": 3})
                self.assertEqual(data["text"][slice(*result.spans["category"])], REMOVE["evidence"])
                self.assertEqual(data, before)
                first, second = [json.loads(c.args[0]) for c in self.post.call_args_list]
                self.assertNotEqual(first["instructions"], second["instructions"])
                for request in (first, second):
                    self.assertIs(request["store"], False)
                    self.assertNotIn("never-export", request["input"])
                    self.assertNotIn("price", request["input"])
                    self.assertEqual(json.loads(request["input"])["facts"], {"category": "Twin", "rooms": 1})
                    self.assertNotIn("changes", json.loads(request["input"]))
                trial = json.loads(second["input"])
                self.assertEqual(trial["text"], data["text"])
                self.assertTrue({"category", "rooms", "adults"} <= {f["id"] for f in trial["fields"]})
                self.assertNotIn("missing", trial)

    def test_disagreement_or_failed_second_read_discards_every_change(self):
        data = hotel("Категория больше не важна, теперь 2 номера и 3 взрослых.")
        all_changes = [REMOVE, ROOMS, ADULTS]
        for second in (
            answer(changes=[ROOMS, ADULTS]),
            answer(changes=[REMOVE, ROOMS]),
            answer(changes=[REMOVE, ADULTS]),
            answer(changes=[REMOVE | {"evidence": "Категория больше"}, ROOMS, ADULTS]),
            answer(changes=[REMOVE | {"value": "Double"}, ROOMS, ADULTS]),
            answer("clarify", []), TimeoutError(),
        ):
            for priced in (False, True):
                with self.subTest(second=second, priced=priced):
                    result = self.interpret(data, answer(changes=all_changes), second, priced=priced)
                    self.assertEqual((result.intent, result.patch), ("handoff", {}))
                    self.assertEqual(self.post.call_count, 2)

    def test_no_verifier_or_exhausted_budget_never_authorizes_erasure(self):
        removal = answer(changes=[REMOVE])
        self.post.return_value = response(removal)
        result = reasoning.interpret(hotel(), transport.propose)
        self.assertEqual((result.intent, result.patch), ("handoff", {}))
        self.post.assert_called_once()
        invalid = answer(changes=[change("category", "Unknown", "Категория")])
        result = self.interpret(hotel(), invalid, invalid, removal)
        self.assertEqual((result.intent, result.patch, self.post.call_count), ("handoff", {}, 3))

    def test_disputed_negation_preserves_existing_choice(self):
        data = hotel("Не убирайте пожелание о категории")
        first = answer(changes=[change("category", None, "убирайте пожелание о категории")])
        result = self.interpret(data, first, answer("clarify", []), priced=True)
        self.assertEqual((result.intent, result.patch, self.post.call_count), ("handoff", {}, 2))
        self.assertEqual(data["facts"]["category"], "Twin")

    def test_known_date_boolean_list_and_sport_session_can_be_withdrawn(self):
        profile = load_profile(Path(__file__).resolve().parents[1] / "architecture/profiles/sport.json")
        context = {"fields": profile["fields"], "private": {"contact"}, "asked": [], "missing": [],
                   "facts": {"service": "yoga", "kind": "class", "session_id": "slot-1", "participants": 2}}
        sport = reasoning.packet("Снимите выбор времени", context, {}, date(2026, 12, 15), {})
        for key, data in (
            ("first", request("Забудьте дату заезда", facts={"first": "2027-01-20"})),
            ("wrap", request("Снимите условие об упаковке", facts={"wrap": False})),
            ("note", sample("Уберите прежний список", facts={"note": "4,7"}) | {"missing": []}),
            ("session_id", sport),
        ):
            with self.subTest(field=key):
                withdrawal = answer(changes=[change(key, None, data["text"])])
                result = self.interpret(data, withdrawal, withdrawal, priced=True)
                self.assertEqual((result.patch, self.post.call_count), ({key: None}, 2))

    def test_explicit_absence_code_and_false_remain_real_values(self):
        for key, value, expected, data in (
            ("wrap", "false", False, request("Не упаковывайте", facts={"wrap": True})),
            ("note", "empty", "empty", sample("Список пуст", facts={"note": "4,7"})),
        ):
            with self.subTest(field=key):
                update = answer(changes=[change(key, value, data["text"])])
                self.assertEqual(self.interpret(data, update, update, priced=True).patch, {key: expected})

    def test_withdrawal_needs_a_current_unique_quote_with_letters(self):
        for text, evidence in (
            ("2", "2"), ("2027!", "2027!"), ("... 🏨", "🏨"),
            ("Категория, Категория", "Категория"), ("Категория", "категория"),
            ("Как раньше", REMOVE["evidence"]),
        ):
            data = hotel(text)
            data["origin"] = REMOVE["evidence"]
            data["clarification"] = {"asked": "adults", "text": REMOVE["evidence"]}
            with self.subTest(text=text), self.assertRaises(ValueError):
                reasoning.checked(data, answer(changes=[REMOVE | {"evidence": evidence}]), 1)

    def test_absent_private_foreign_or_undeclared_fields_cannot_be_removed(self):
        for key in ("adults", "internal", "price", "session_id", "confirmation"):
            with self.subTest(field=key), self.assertRaises(ValueError):
                reasoning.checked(hotel(), answer(changes=[REMOVE | {"field": key}]), 1)
        for data in (hotel(facts={}), hotel(missing=["category"]), hotel(text="tWiN")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                reasoning.checked(data, answer(changes=[REMOVE | {"evidence": data["text"]}]), 1)

    def test_no_withdrawal_channel_without_known_public_facts(self):
        data = hotel(facts={"price": 5000, "internal": "never-export"})
        self.assertEqual(data["facts"], {})
        self.post.return_value = response(answer(changes=[REMOVE]))
        with self.assertRaises(ValueError):
            transport.propose(data)
        body = json.loads(self.post.call_args.args[0])
        item = body["text"]["format"]["schema"]["properties"]["changes"]["items"]
        self.assertEqual(item["properties"]["value"], {"type": "string"})
        self.assertNotIn(transport._WITHDRAW, body["instructions"])

    def test_malformed_conflicting_and_overlapping_removals_fail_closed(self):
        data = hotel("Категория больше не важна, Double")
        for bad in (
            answer(changes=[REMOVE, REMOVE]),
            answer(changes=[REMOVE, change("category", "Double", "Double")]),
            answer(changes=[REMOVE, change("rooms", None, "больше не важна")]),
            answer(changes=[REMOVE], ask="category"), answer(changes=[REMOVE], ask=None),
            answer("pause", [REMOVE]), answer("handoff", [REMOVE]),
            answer(changes=[REMOVE | {"value": False}]), answer(changes=[REMOVE | {"evidence": None}]),
            answer(changes=[{"field": "category", "evidence": REMOVE["evidence"]}]),
        ):
            with self.subTest(answer=bad), self.assertRaises(ValueError):
                reasoning.checked(data, bad, 1)

    def test_literal_null_string_is_text_and_never_a_removal(self):
        data = hotel("Комментарий null", facts={"note": "раньше"})
        literal = answer(changes=[change("note", "null", "null")])
        self.assertEqual(self.interpret(data, literal, literal).patch, {"note": "null"})

    def test_private_contact_in_withdrawal_blocks_http(self):
        result = self.interpret(hotel("Категория больше не важна, demo@example.invalid"))
        self.assertEqual((result.intent, result.patch), ("handoff", {}))
        self.post.assert_not_called()

    @patch.object(other_models, "HTTPSConnection")
    def test_pilot_adapters_preserve_nullable_value_schema_and_return_json_null(self, connect):
        http = connect.return_value
        reply = http.getresponse.return_value
        reply.status = 200
        data = hotel()
        withdrawal = answer(changes=[REMOVE])
        for phase in (False, True, "complete"):
            payload = json.loads(transport._request(data, "fixture", verification=phase)[0])
            schema = payload["text"]["format"]["schema"]
            item = schema["properties"]["changes"]["items"]
            self.assertIn("value", item["required"])
            value = item["properties"]["value"]
            kinds = [x["type"] for x in value["anyOf"]] if "anyOf" in value else value["type"]
            self.assertCountEqual(kinds, ["string", "null"])
            for provider, model, fixture, schema_path in (
                ("anthropic", fixtures.CLAUDE, fixtures.claude, ("output_config", "format", "schema")),
                ("gemini", fixtures.GEMINI, fixtures.google, ("generationConfig", "responseJsonSchema")),
                ("qwen", fixtures.QWEN, fixtures.qwen, ("response_format", "json_schema", "schema")),
            ):
                with self.subTest(phase=phase, provider=provider):
                    with patch.object(fixtures, "answer", return_value=withdrawal):
                        reply.read.return_value = json.dumps(fixture()).encode()
                    parsed, _ = other_models.call(provider, model, fixtures.SECRET, payload)
                    self.assertEqual(parsed, withdrawal)
                    self.assertEqual(reasoning.checked(data, parsed, 1).patch, {"category": None})
                    wire = json.loads(http.request.call_args.kwargs["body"])
                    for key in schema_path:
                        wire = wire[key]
                    self.assertEqual(wire, schema)
