"""Offline contract tests for the opt-in OpenAI adapter. No network or real keys."""
import json
from unittest import TestCase
from unittest.mock import patch

from .core import openai_provider
from .lab import assistant


FIELDS = [{"id": "count", "title": "Штук", "type": "number", "min": 1, "max": 10}]
TEXT = "🧰 Нужно две штуки"


def context(**changes):
    return dict(turn_id="internal-turn", text=TEXT, fields=FIELDS, missing=["count"],
                facts={"count": 4}, origin={"summary": "Расходные материалы", "id": "hidden"}) | changes


def response(answer=None):
    if answer is None:
        answer = {"intent": "update", "changes": [{"field": "count", "quote": "две"}]}
    return {"status": "completed", "output": [
        {"type": "reasoning"},
        {"type": "message", "role": "assistant", "status": "completed",
         "content": [{"type": "output_text", "text": json.dumps(answer)}]}
    ]}


class ProviderTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {
            "AXON_OPENAI_API_KEY": "fixture-key", "AXON_OPENAI_MODEL": "fixture-model",
            "OPENAI_BASE_URL": "https://example.invalid", "OPENAI_API_KEY": "ignored",
        }, clear=True))
        self.https = self.enterContext(patch.object(openai_provider, "HTTPSConnection"))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.respond(response())

    def respond(self, obj):
        self.reply.read.return_value = json.dumps(obj).encode()

    def test_request_scope_and_local_unicode_offsets(self):
        answer = openai_provider.provide(context())
        self.assertEqual(answer, {"turn_id": "internal-turn", "intent": "update", "changes": [
            {"field": "count", "value": 2, "span": [8, 11]}]})
        self.https.assert_called_once_with("api.openai.com", timeout=10)
        call = self.conn.request.call_args
        self.assertEqual(call.args, ("POST", "/v1/responses"))
        self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer fixture-key")
        wire = call.kwargs["body"].decode()
        self.assertNotIn("fixture-key", wire)
        payload = json.loads(wire)
        self.assertEqual(payload["model"], "fixture-model")
        self.assertIs(payload["store"], False)
        self.assertNotIn("tools", payload)
        fmt = payload["text"]["format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertIs(fmt["strict"], True)
        for obj in (fmt["schema"], fmt["schema"]["properties"]["changes"]["items"]):
            self.assertIs(obj["additionalProperties"], False)
            self.assertEqual(set(obj["required"]), set(obj["properties"]))
        data = json.loads(payload["input"])
        self.assertEqual(set(data), {"fields", "missing", "text", "origin"})
        self.assertEqual(data["origin"], {"summary": "Расходные материалы"})
        self.assertNotIn("Расходные материалы", payload["instructions"])
        self.conn.close.assert_called_once()

    def test_interpret_preserves_server_validation_and_private_fields(self):
        fields = FIELDS + [{"id": "email", "type": "text", "title": "Почта", "max_length": 50}]
        result = assistant.interpret(openai_provider.provide, turn_id="t", text=TEXT,
                                     fields=fields, private={"email"}, facts={"email": "secret@example.invalid"},
                                     missing=["count", "email"])
        self.assertEqual(result.patch, {"count": 2})
        self.assertEqual(result.spans, {"count": (8, 11)})
        self.assertNotIn(b"email", self.conn.request.call_args.kwargs["body"])

    def test_iso_date_and_unapproved_origin(self):
        fields = [{"id": "day", "title": "Дата", "type": "date"}]
        self.respond(response({"intent": "update", "changes": [{"field": "day", "quote": "2027-01-12"}]}))
        data = context(text="На 2027-01-12", fields=fields, missing=["day"],
                       origin={"status": "pending", "summary": "internal-note"})
        self.assertEqual(openai_provider.provide(data)["changes"][0]["span"], [3, 13])
        self.assertNotIn(b"internal-note", self.conn.request.call_args.kwargs["body"])

    def test_no_network_for_sensitive_oversized_or_unconfigured_input(self):
        for value in ("+996 (555) 11-22-33", "１２３４５６７８９", "a@example.invalid",
                      "https://example.invalid/token", "мой пароль: demo", "x" * 8001):
            with self.subTest(value=value[:20]), self.assertRaises(ValueError):
                openai_provider.provide(context(text=value))
        with self.assertRaises(ValueError):
            openai_provider.provide(context(origin={"summary": "Пишите в @private"}))
        with self.assertRaises(ValueError):
            openai_provider.provide(context(fields=[FIELDS[0] | {"title": "x" * 25000}]))
        for key in ("AXON_OPENAI_API_KEY", "AXON_OPENAI_MODEL"):
            with patch.dict("os.environ", {key: ""}), self.assertRaises(ValueError):
                openai_provider.provide(context())
        self.https.assert_not_called()

    def test_compact_period_does_not_mask_phone_prefix_suffix_or_contacts(self):
        text = "Перенесём на 15.02–17.02"
        self.assertEqual(openai_provider._public_text(text), text)
        for blocked in ("+996 15.02–17.02", "15.02–17.02 88", "15.02–17.02, +000 123 4567",
                        "15.02–31.02", "15.02-17.02", "15.02–17.02, demo@example.invalid"):
            with self.subTest(text=blocked), self.assertRaises(ValueError):
                openai_provider._public_text(blocked)

    def test_reject_origin_only_repeated_or_unauthorized_evidence(self):
        for field, quote, text in [("count", "две", "Нужно"), ("count", "две", "две, ещё две"),
                                   ("price", "две", TEXT), ("count", "сто", "сто")]:
            self.respond(response({"intent": "update", "changes": [{"field": field, "quote": quote}]}))
            with self.subTest(field=field, text=text), self.assertRaises(ValueError):
                openai_provider.provide(context(text=text, origin={"summary": "две"}))

    def test_no_redirect_no_error_content_and_bounded_response(self):
        self.reply.status = 307
        with self.assertRaisesRegex(ValueError, "^provider_unavailable$"):
            openai_provider.provide(context())
        self.conn.request.assert_called_once()
        self.reply.read.assert_not_called()
        self.reply.status = 200
        self.reply.read.return_value = b" " * (openai_provider._MAX_RESPONSE + 1)
        with self.assertRaises(ValueError):
            openai_provider.provide(context())
        self.reply.read.assert_called_once_with(openai_provider._MAX_RESPONSE + 1)
        self.conn.getresponse.side_effect = TimeoutError("secret payload")
        result = assistant.interpret(openai_provider.provide, turn_id="t", text=TEXT, fields=FIELDS,
                                     facts={}, missing=["count"], private=set())
        self.assertEqual((result.intent, result.attempts, result.reason), ("handoff", 1, "provider_error"))
        self.assertEqual(self.conn.close.call_count, 3)

    def test_failed_or_unexpected_model_responses(self):
        refused = response()
        refused["output"][-1]["content"] = [{"type": "refusal", "refusal": "x"}]
        extra = response()
        extra["output"].append({"type": "function_call"})
        for obj in (refused, extra, response() | {"status": "incomplete"},
                    response({"intent": "confirm", "changes": []}),
                    response({"intent": "clarify", "changes": [], "extra": True})):
            self.respond(obj)
            with self.assertRaises(ValueError):
                openai_provider.provide(context())
        for intent in ("handoff", "clarify"):
            self.respond(response({"intent": intent, "changes": []}))
            self.assertEqual(openai_provider.provide(context())["intent"], intent)

