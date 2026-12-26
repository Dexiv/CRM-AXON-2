import json
import re
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import stand  # noqa: F401  puts the CRM core on the path
from stand_channels import (DEFAULT_MODEL, OPENROUTER_HOST, OPENROUTER_PATH, bot_id, channel_env, install_openrouter,
                            make_openrouter_post, model_alias, model_env, parse_env_text, read_env_file, settings_of,
                            start_manual)

TOKEN = "7000000001:fake_token_for_tests_only_000000000"
CORE_MODEL = re.compile(r"[A-Za-z0-9_.:-]{1,128}")  # axon.core.model_transport._invoke


class EnvFile(unittest.TestCase):
    def test_reads_only_allowlisted_keys(self):
        text = ("\ufeff# comment\n\nTELEGRAM_BOT_TOKEN=abc\nOPENROUTER_API_KEY = 'k-1'\nOPENROUTER_MODEL=\"m/x:free\"\n"
                "AXON_SECRET_KEY=nope\nPATH=nope\nbroken line\n")
        self.assertEqual(parse_env_text(text),
                         {"TELEGRAM_BOT_TOKEN": "abc", "OPENROUTER_API_KEY": "k-1", "OPENROUTER_MODEL": "m/x:free"})

    def test_empty_values_are_absent(self):
        self.assertEqual(parse_env_text("TELEGRAM_BOT_TOKEN=\nOPENROUTER_API_KEY=  \n"), {})

    def test_missing_file_means_everything_off(self):
        self.assertEqual(read_env_file(Path(tempfile.gettempdir()) / f"absent-{uuid4().hex}.env"), {})

    def test_settings_validate_and_default_the_model(self):
        settings = settings_of({"TELEGRAM_BOT_TOKEN": TOKEN, "OPENROUTER_API_KEY": "sk-or-v1-test"})
        self.assertEqual((settings.token, settings.model), (TOKEN, DEFAULT_MODEL))
        self.assertEqual(settings_of({"OPENROUTER_API_KEY": "k", "OPENROUTER_MODEL": "a/b:free"}).model, "a/b:free")
        off = settings_of({})
        self.assertEqual((off.token, off.key), (None, None))

    def test_settings_refuse_malformed_values_without_echoing_them(self):
        for bad in ({"TELEGRAM_BOT_TOKEN": "not a token"}, {"OPENROUTER_API_KEY": "has space"},
                    {"OPENROUTER_API_KEY": "k", "OPENROUTER_MODEL": "bad model!"}):
            with self.subTest(bad=list(bad)), self.assertRaises(ValueError) as caught:
                settings_of(bad)
            self.assertFalse(any(value in str(caught.exception) for value in bad.values()))


class ManualStart(unittest.TestCase):
    def test_without_the_file_nothing_starts_and_stop_is_harmless(self):
        from contextlib import redirect_stdout
        from io import StringIO
        out = StringIO()
        with redirect_stdout(out):
            stop = start_manual(Path(tempfile.gettempdir()) / f"absent-{uuid4().hex}.env", 0)
            stop()
        self.assertIn("выключены", out.getvalue())

    def test_a_malformed_file_starts_nothing_and_does_not_echo_values(self):
        from contextlib import redirect_stdout
        from io import StringIO
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env.stand"
            path.write_text("TELEGRAM_BOT_TOKEN=secret-looking value\n", encoding="utf-8")
            out = StringIO()
            with redirect_stdout(out):
                start_manual(path, 0)()
        self.assertIn("неверный формат", out.getvalue())
        self.assertNotIn("secret-looking", out.getvalue())


class Names(unittest.TestCase):
    def test_bot_id_is_the_number_before_the_colon(self):
        self.assertEqual(bot_id(TOKEN), "7000000001")

    def test_model_alias_passes_the_core_check(self):
        alias = model_alias(DEFAULT_MODEL)
        self.assertTrue(CORE_MODEL.fullmatch(alias), alias)
        self.assertTrue(CORE_MODEL.fullmatch(model_alias("x" * 300)))

    def test_channel_env(self):
        channel = uuid4()
        env = channel_env(channel, TOKEN, "s" * 32)
        prefix = f"AXON_CHANNEL_{channel.hex.upper()}_"
        self.assertEqual(env, {prefix + "SECRET": "s" * 32, prefix + "TOKEN": TOKEN, prefix + "ALLOW_SEND": "1"})

    def test_channel_env_refuses_a_secret_telegram_would_not_accept(self):
        for bad in ("short", "has space" * 4, "x" * 257):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                channel_env(uuid4(), TOKEN, bad)

    def test_model_env_lists_the_organization(self):
        tenant = uuid4()
        env = model_env("sk-test", DEFAULT_MODEL, tenant)
        self.assertEqual(env, {"AXON_OPENAI_API_KEY": "sk-test", "AXON_OPENAI_MODEL": model_alias(DEFAULT_MODEL),
                               "AXON_MODEL_ORGS": str(tenant)})


class OpenRouter(unittest.TestCase):
    def test_legacy_explicit_adapter_does_not_log_provider_error_text(self):
        from contextlib import redirect_stdout
        from io import StringIO
        def exchange(*args):
            raise ValueError("PROVIDER-DETAIL-DO-NOT-LOG")
        post=make_openrouter_post("nvidia/model:free",exchange=exchange)
        out=StringIO()
        with redirect_stdout(out), self.assertRaises(ValueError):
            post(b'{"input":"synthetic"}',"synthetic-key")
        self.assertIn("provider_unavailable",out.getvalue())
        self.assertNotIn("PROVIDER-DETAIL",out.getvalue())
        self.assertNotIn("synthetic-key",out.getvalue())

    def test_posts_the_core_body_to_openrouter_with_the_real_model(self):
        calls = []

        def exchange(factory, host, path, headers, body):
            calls.append((host, path, headers, json.loads(body)))
            return 200, json.dumps({"status": "completed", "output": []}).encode()
        post = make_openrouter_post("nvidia/model:free", exchange=exchange)
        body = json.dumps({"model": "nvidia_model:free", "store": False, "input": "привет"},
                          ensure_ascii=False, separators=(",", ":")).encode()
        self.assertEqual(post(body, "sk-test"), {"status": "completed", "output": []})
        host, path, headers, sent = calls[0]
        self.assertEqual((host, path), (OPENROUTER_HOST, OPENROUTER_PATH))
        self.assertEqual(headers["Authorization"], "Bearer sk-test")
        # Reasoning off: the free reasoning models otherwise spend max_output_tokens before answering.
        self.assertEqual(sent, {"model": "nvidia/model:free", "store": False, "input": "привет", "reasoning": {"enabled": False}})

    def test_install_replaces_and_restores_the_core_hook(self):
        from axon.core import openai_provider
        original = openai_provider._post
        restore = install_openrouter("a/b:free")
        try:
            self.assertIsNot(openai_provider._post, original)
        finally:
            restore()
        self.assertIs(openai_provider._post, original)


class Gemini(unittest.TestCase):
    """The core's Responses API body in Gemini's generateContent, and Gemini's answer in the core's Responses shape."""
    schema = {"type": "object", "additionalProperties": False, "required": ["intent"],
              "properties": {"intent": {"type": "string", "enum": ["clarify"]}}}
    body = {"model": "gemini-x", "store": False, "max_output_tokens": 1024, "instructions": "Правила",
            "input": "{\"text\":\"привет\"}", "text": {"format": {"type": "json_schema", "name": "p", "strict": True, "schema": schema}}}

    def test_request_keeps_instructions_input_schema_and_limit(self):
        from stand_channels import gemini_request
        wire = gemini_request(self.body, "gemini-3.5-flash-lite")
        self.assertEqual(wire["systemInstruction"], {"parts": [{"text": "Правила"}]})
        self.assertEqual(wire["contents"], [{"role": "user", "parts": [{"text": "{\"text\":\"привет\"}"}]}])
        self.assertEqual(wire["generationConfig"]["responseJsonSchema"], self.schema)
        self.assertEqual(wire["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(wire["generationConfig"]["maxOutputTokens"], 1024)
        self.assertEqual(wire["generationConfig"]["thinkingConfig"], {"thinkingLevel": "minimal"})
        self.assertEqual(wire["generationConfig"]["temperature"], 0)

    def test_older_models_get_no_thinking_budget(self):
        from stand_channels import gemini_request
        self.assertEqual(gemini_request(self.body, "gemini-2.5-flash")["generationConfig"]["thinkingConfig"], {"thinkingBudget": 0})

    def test_list_input_is_joined_as_user_text(self):
        from stand_channels import gemini_request
        body = {**self.body, "input": [{"role": "user", "content": "один"}, {"role": "user", "content": [{"type": "input_text", "text": "два"}]}]}
        self.assertEqual(gemini_request(body, "gemini-3.5-flash-lite")["contents"][0]["parts"][0]["text"], "один\nдва")

    def test_answer_becomes_a_completed_responses_message(self):
        from stand_channels import gemini_response
        answer = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{\"intent\": \"clarify\"}"}]}}],
                  "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 3}}
        self.assertEqual(gemini_response(answer), {
            "status": "completed", "error": None, "incomplete_details": None,
            "output": [{"type": "message", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": "{\"intent\": \"clarify\"}"}]}],
            "usage": {"input_tokens": 10, "output_tokens": 3}})

    def test_thoughts_are_left_out_and_a_cut_answer_is_incomplete(self):
        from stand_channels import gemini_response
        thought = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "думаю", "thought": True}, {"text": "{}"}]}}]}
        self.assertEqual(gemini_response(thought)["output"][0]["content"][0]["text"], "{}")
        cut = gemini_response({"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{"}]}}]})
        self.assertEqual((cut["status"], cut["incomplete_details"]), ("incomplete", {"reason": "max_output_tokens"}))

    def test_a_blocked_or_empty_answer_is_refused(self):
        from stand_channels import gemini_response
        for bad in ({}, {"candidates": []}, {"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]}):
            with self.subTest(bad=bad):
                self.assertEqual(gemini_response(bad)["status"], "failed")
        arbitrary={"candidates":[{"finishReason":"PROVIDER-DETAIL-DO-NOT-LOG","content":{"parts":[]}}]}
        safe=gemini_response(arbitrary)
        self.assertEqual(safe["error"],{"message":"gemini_failed"})
        self.assertNotIn("PROVIDER-DETAIL",json.dumps(safe))

    def test_web_only_loads_no_other_settings_or_starts_channels(self):
        from unittest.mock import patch
        from stand_channels import start_manual, TRACE
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/".env.stand"
            path.write_text("GEMINI_API_KEY=synthetic-test-key\nTELEGRAM_BOT_TOKEN=invalid\nOPENROUTER_MODEL=invalid\nMODEL_TRACE=1\n")
            with patch("stand_channels.configure_model",return_value=lambda:None) as model, patch("stand_channels.start_telegram") as telegram:
                stop=start_manual(path,0,web_only=True,max_model_requests=3)
                try:
                    config=model.call_args.args[0]
                    self.assertEqual(config.gemini_key,"synthetic-test-key")
                    self.assertIsNone(config.token)
                    self.assertIsNone(config.key)
                    self.assertFalse(TRACE["on"])
                    self.assertEqual(model.call_args.kwargs["max_model_requests"],3)
                    telegram.assert_not_called()
                finally:
                    stop()

    def test_wire_errors_are_categorical_and_budget_never_retries(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from stand_channels import make_gemini_post,ModelBudget,GeminiUnavailable,LAST_MODEL_CALL
        for status,want in ((401,"auth"),(403,"auth"),(404,"model_not_found"),(429,"quota"),(503,"upstream"),(400,"invalid_request")):
            calls=[]
            def exchange(*args):
                calls.append(1)
                return status,b'{"error":{"message":"SECRET-LIKE-PROVIDER-DETAIL"}}'
            budget=ModelBudget(1)
            send=make_gemini_post("gemini-3.5-flash-lite",exchange=exchange,budget=budget)
            out=StringIO()
            with redirect_stdout(out):
                with self.assertRaisesRegex(GeminiUnavailable,want):
                    send(json.dumps(self.body).encode(),"fake-secret")
                self.assertEqual(LAST_MODEL_CALL["outcome"],want)
                with self.assertRaisesRegex(GeminiUnavailable,want if want in ("auth","model_not_found","quota") else "budget"):
                    send(json.dumps(self.body).encode(),"fake-secret")
            self.assertEqual(calls,[1])
            self.assertEqual(budget.attempts,1)
            self.assertNotIn("SECRET-LIKE",out.getvalue())
            self.assertNotIn("fake-secret",out.getvalue())

    def test_gemini_key_is_read_and_preferred(self):
        from stand_channels import settings_of
        s = settings_of({"GEMINI_API_KEY": "AQ.abc_DEF-123", "OPENROUTER_API_KEY": "sk-or-v1-" + "a" * 64})
        self.assertEqual((s.gemini_key, s.gemini_model), ("AQ.abc_DEF-123", "gemini-3.5-flash-lite"))


if __name__ == "__main__":
    unittest.main()
