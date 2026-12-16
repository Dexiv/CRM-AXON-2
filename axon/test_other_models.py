"""HTTP fixtures only. Run without settings, keys, accounts or a database."""
import json
from unittest import TestCase
from unittest.mock import patch

from tools import other_models as adapters
from .core import model_transport
from .test_model_transport import packet, answer

GEMINI = "gemini-3.8-flash"
CLAUDE = "claude-haiku-5-5"
QWEN = "qwen3.8-flash"
SECRET = "only-a-test-placeholder"


def google(reason="STOP"):
    return {"modelVersion": GEMINI, "usageMetadata": {
        "promptTokenCount": 51, "cachedContentTokenCount": 12, "candidatesTokenCount": 22,
        "thoughtsTokenCount": 9, "totalTokenCount": 82},
        "candidates": [{"finishReason": reason, "content": {"role": "model", "parts": [
            {"text": "internal", "thought": True}, {"text": json.dumps(answer()), "thoughtSignature": "x"}]}}]}


def claude(reason="end_turn"):
    return {"model": CLAUDE, "type": "message", "role": "assistant", "stop_reason": reason,
            "usage": {"input_tokens": 61, "output_tokens": 13, "cache_read_input_tokens": 15,
                      "cache_creation_input_tokens": 3},
            "content": [{"type": "thinking", "thinking": "internal"},
                        {"type": "text", "text": json.dumps(answer())}]}


def qwen(reason="stop"):
    return {"model": QWEN, "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                                     "prompt_tokens_details": {"cached_tokens": 10}},
            "choices": [{"finish_reason": reason, "message": {"role": "assistant",
                                                              "content": json.dumps(answer())}}]}


class AdapterContract(TestCase):
    def setUp(self):
        self.connect = self.enterContext(patch.object(adapters, "HTTPSConnection"))
        self.http = self.connect.return_value
        self.response = self.http.getresponse.return_value
        self.response.status = 200
        self.payload = json.loads(model_transport._request(packet(), GEMINI)[0])

    def run_call(self, fixture, provider="gemini"):
        self.response.read.return_value = json.dumps(fixture).encode()
        model = {"gemini": GEMINI, "anthropic": CLAUDE, "qwen": QWEN}[provider]
        return adapters.call(provider, model, SECRET, self.payload)

    def rejected(self, fixture, provider="gemini"):
        with self.assertRaises(adapters.ProviderError) as error:
            self.run_call(fixture, provider)
        self.assertEqual(str(error.exception), "provider_unavailable")
        self.assertIsNone(error.exception.__context__)
        return error.exception.usage

    def wire(self, host, path, header):
        self.connect.assert_called_once_with(host, timeout=10)
        self.http.request.assert_called_once()
        self.http.close.assert_called_once()
        req = self.http.request.call_args
        self.assertEqual(req.args, ("POST", path))
        self.assertEqual(req.kwargs["headers"][header], ("Bearer " if header == "Authorization" else "") + SECRET)
        self.assertEqual(req.kwargs["headers"]["Content-Type"], "application/json")
        self.assertNotIn(SECRET.encode(), req.kwargs["body"])
        self.response.read.assert_called_once_with(64 * 1024 + 1)
        return json.loads(req.kwargs["body"])

    @patch.dict("os.environ", AXON_PILOT_QWEN_WORKSPACE="ws-test")
    def test_qwen_preserves_schema_and_cache_counts(self):
        data, usage = self.run_call(qwen(), "qwen")
        self.assertEqual(data, answer())
        self.assertEqual(usage, dict(input_tokens=100, output_tokens=20, cache_read_tokens=10,
                                     cache_write_tokens=0, resolved_model=QWEN))
        body = self.wire("ws-test.ap-southeast-1.maas.aliyuncs.com",
                         "/compatible-mode/v1/chat/completions", "Authorization")
        self.assertFalse(body["enable_thinking"])
        self.assertEqual(body["max_tokens"], 1024)
        fmt = self.payload["text"]["format"]
        self.assertEqual(body["response_format"]["json_schema"],
                         {k: fmt[k] for k in ("schema", "name", "strict")})
        self.assertEqual(body["messages"], [{"role": "system", "content": self.payload["instructions"]},
                                            {"role": "user", "content": self.payload["input"]}])

    @patch.dict("os.environ", AXON_PILOT_QWEN_WORKSPACE="ws-test")
    def test_qwen_rejects_partial_or_wrong_result_and_bad_accounting(self):
        for fixture in (qwen("length"), qwen() | {"model": "other"}):
            self.assertEqual(self.rejected(fixture, "qwen")["output_tokens"], 20)
        for field in ("refusal", "tool_calls", "function_call"):
            fixture = qwen()
            fixture["choices"][0]["message"][field] = "blocked"
            self.rejected(fixture, "qwen")
        fixture = qwen()
        fixture["usage"]["prompt_tokens_details"]["cached_tokens"] = 101
        self.assertIsNone(self.run_call(fixture, "qwen")[1]["input_tokens"])

    def test_qwen_only_accepts_single_workspace_label(self):
        for value in ("", "a.b", "a/b", "a:80", "a@b", "-invalid", "x" * 64):
            with patch.dict("os.environ", AXON_PILOT_QWEN_WORKSPACE=value):
                self.rejected(qwen(), "qwen")
        self.connect.assert_not_called()

    def test_gemini_counts_thoughts_without_double_counting_cached_prompt(self):
        data, usage = self.run_call(google())
        self.assertEqual(data, answer())
        self.assertEqual(usage, dict(input_tokens=51, output_tokens=31, cache_read_tokens=12,
                                     cache_write_tokens=0, resolved_model=GEMINI))
        body = self.wire("generativelanguage.googleapis.com",
                         f"/v1beta/models/{GEMINI}:generateContent", "x-goog-api-key")
        self.assertEqual(body, {
            "systemInstruction": {"parts": [{"text": self.payload["instructions"]}]},
            "contents": [{"role": "user", "parts": [{"text": self.payload["input"]}]}],
            "generationConfig": {"maxOutputTokens": 1024, "responseMimeType": "application/json",
                                 "responseJsonSchema": self.payload["text"]["format"]["schema"]}})

    def test_claude_counts_cache_read_and_write_once_and_keeps_verifier_schema(self):
        self.payload = json.loads(model_transport._request(packet(), CLAUDE, verification=True)[0])
        data, usage = self.run_call(claude(), "anthropic")
        self.assertEqual(data, answer())
        self.assertEqual(usage, dict(input_tokens=79, output_tokens=13, cache_read_tokens=15,
                                     cache_write_tokens=3, resolved_model=CLAUDE))
        body = self.wire("api.anthropic.com", "/v1/messages", "x-api-key")
        self.assertEqual(self.http.request.call_args.kwargs["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(body, {
            "model": CLAUDE, "system": self.payload["instructions"], "max_tokens": 1024,
            "messages": [{"role": "user", "content": self.payload["input"]}],
            "output_config": {"format": {"type": "json_schema",
                                         "schema": self.payload["text"]["format"]["schema"]}}})

    def test_refusal_and_truncation_keep_consumption(self):
        for reason in ("MAX_TOKENS", "SAFETY"):
            self.assertEqual(self.rejected(google(reason))["output_tokens"], 31)
        for reason in ("refusal", "max_tokens", "tool_use"):
            self.assertEqual(self.rejected(claude(reason), "anthropic")["input_tokens"], 79)
        blocked = google() | {"promptFeedback": {"blockReason": "SAFETY"}}
        self.assertEqual(self.rejected(blocked)["input_tokens"], 51)

    def test_missing_invalid_and_zero_counts_are_distinct(self):
        _, usage = self.run_call(google() | {"usageMetadata": {}, "modelVersion": SECRET})
        self.assertIsNone(usage["input_tokens"])
        self.assertIsNone(usage["output_tokens"])
        self.assertIsNone(usage["resolved_model"])
        _, usage = self.run_call(claude() | {"usage": {"input_tokens": True, "output_tokens": 0}}, "anthropic")
        self.assertIsNone(usage["input_tokens"])
        self.assertEqual(usage["output_tokens"], 0)
        _, usage = self.run_call(google() | {"usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 0}})
        self.assertEqual(usage["input_tokens"], 5)
        self.assertEqual(usage["output_tokens"], 0)
        self.assertEqual(usage["cache_read_tokens"], 0)

    def test_ambiguous_candidates_tools_duplicate_or_extra_keys_are_rejected(self):
        reply = google()
        reply["candidates"] *= 2
        self.rejected(reply)
        reply = claude()
        reply["content"].append({"type": "tool_use"})
        self.rejected(reply, "anthropic")
        for text in ('{"intent":"update","intent":"pause","changes":[],"ask":""}',
                     json.dumps(answer() | {"other": 1}), "broken", "[1]"):
            reply = claude()
            reply["content"][-1]["text"] = text
            self.assertEqual(self.rejected(reply, "anthropic")["output_tokens"], 13)

    def test_redirect_never_forwards_credentials(self):
        self.response.status = 307
        self.rejected(google())
        self.connect.assert_called_once()
        self.http.request.assert_called_once()
        self.http.close.assert_called_once()

    def test_timeout_redacted_and_not_retried(self):
        self.http.request.side_effect = TimeoutError(SECRET)
        usage = self.rejected(google())
        self.assertIsNone(usage["input_tokens"])
        self.http.request.assert_called_once()
        self.http.close.assert_called_once()

    def test_invalid_route_headers_or_request_size_stop_before_connect(self):
        for provider, model, token in (("other", CLAUDE, SECRET), ("gemini", GEMINI + "?key=", SECRET),
                                       ("gemini", GEMINI + "/path", SECRET), ("gemini", GEMINI, ""),
                                       ("anthropic", CLAUDE, SECRET + "\r\ninjected")):
            with self.assertRaises(adapters.ProviderError):
                adapters.call(provider, model, token, self.payload)
        self.payload["input"] = "a" * 24576
        self.rejected(google())
        self.connect.assert_not_called()

    def test_response_bytes_are_bounded_and_connection_closed(self):
        self.rejected(google() | {"padding": "a" * 65536})
        self.response.read.assert_called_once_with(65537)
        self.http.close.assert_called_once()
