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


if __name__ == "__main__":
    unittest.main()
