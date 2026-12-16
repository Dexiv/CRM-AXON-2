"""The blind bank never serves as a model simulator or a credential check."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tools import blind_suite, model_pilot as pilot


class BlindInputTests(TestCase):
    def test_balanced_order_within_profiles(self):
        pair = pilot.PANELS["core"]
        first = [pilot.provider_order(pair, i, 0, "blind")[0] for i in range(12)]
        for offset in (0, 1):
            self.assertEqual(first[offset::2].count(pair[0]), 3)
        for i, name in enumerate(first):
            self.assertNotEqual(pilot.provider_order(pair, i, 1, "blind")[0], name)

    def test_early_handoff_keeps_observed_cost_but_no_success_price(self):
        cases = [dict(id=n, profile="x", turns=[{}, {}]) for n in ("one", "two")]
        turn = dict(ms=1, mode="auto", errors=[])
        rows = [dict(cases[0], turns=[turn, turn], finished=True, passed=True),
                dict(cases[1], turns=[dict(turn, mode="waiting", errors=["unexpected_handoff"])],
                     finished=True, passed=False)]
        meter = pilot.Meter("openai", None, live=True, max_calls=3, budget=pilot.Decimal("0.10"))
        meter.calls.append(dict(ms=1, verification=False, usd="0.02"))
        meter.spent = pilot.Decimal("0.02")
        result = pilot.summarize(rows, meter, cases, 1)
        self.assertFalse(result["complete"])
        self.assertIsNone(result["usd_per_success"])
        self.assertEqual(result["total_usd"], "0.02")

    def test_sealed_and_unscripted(self):
        cases, meta = pilot.read_suite("blind")
        self.assertTrue(blind_suite.unchanged(meta["blind_banks"]))
        self.assertEqual(len({c["id"] for c in cases}), 12)
        self.assertEqual([c["profile"] for c in cases], ["hotel", "sport"] * 6)
        self.assertEqual(sum(len(c["turns"]) for c in cases), 41)
        for c in cases:
            for step in c["turns"]:
                self.assertNotIn("script", step)
        self.assertEqual(len(pilot.read_suite("blind", True)[0]), 1)

    def test_mutated_input_fails_before_evaluation(self):
        with patch("tools.blind_suite.path") as path:
            path.return_value.read_bytes.return_value = b'{}'
            with self.assertRaisesRegex(ValueError, "bank changed"):
                blind_suite.read()

    def test_preflight_never_asks_for_secrets(self):
        out = StringIO()
        with patch("sys.argv", ["pilot", "--suite", "blind"]), redirect_stdout(out), \
                patch.object(pilot, "credentials") as credentials, patch.object(pilot, "run") as run:
            pilot.main()
            credentials.assert_not_called()
            run.assert_not_called()
        meta = json.loads(out.getvalue())
        self.assertEqual((meta["mode"], meta["model_calls"], meta["turns"]), ("preflight", 0, 41))
        self.assertNotIn("text", out.getvalue())

    def test_wrong_mode_never_prompts(self):
        for extra in (["--prompt-keys"], ["--live", "--provider", "openai"], ["--budget", "NaN"]):
            with patch("sys.argv", ["pilot", "--suite", "blind", *extra]), redirect_stderr(StringIO()), \
                    patch("getpass.getpass") as prompt, self.assertRaises(SystemExit) as result:
                pilot.main()
            self.assertEqual(result.exception.code, 2)
            prompt.assert_not_called()

    def test_direct_call_cannot_use_scripted_model_or_single_vendor(self):
        for live, providers in [(False, ["openai", "anthropic"]), (True, ["openai"])]:
            args = SimpleNamespace(live=live, suite="blind", smoke=False)
            with self.assertRaisesRegex(ValueError, "live core pair"):
                pilot.run(args, dict.fromkeys(providers))

