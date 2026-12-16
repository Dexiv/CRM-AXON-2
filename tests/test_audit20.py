"""Control examples for paired analysis. All values are synthetic."""
from decimal import Decimal
import unittest

from audit20 import ledger, eligible
from compare20 import paired
from tools.pilot_meter import price


def turn(q=None, *, errors=(), deferred=None):
    return dict(asked=q, errors=list(errors), deferred_question=deferred)


def row(*turns):
    return [dict(id="x", turns=list(turns), passed=not any(t["errors"] for t in turns))]


class Comparison(unittest.TestCase):
    def test_never_credit_early_stop_as_saved_repetition(self):
        old = row(turn("a"), turn("a"), turn("a"))
        new = row(turn("a"), turn(errors=["fields"]))
        values = paired(old, new, {"x", "y"})
        self.assertEqual(values["matched_clean_turns"], 1)
        self.assertEqual(values["before_repeats"], values["after_repeats"])
        self.assertEqual(values["outcomes"]["not_attempted"], ["y"])
        self.assertEqual(values["outcomes"]["before_only"], ["x"])

    def test_receipt_is_not_a_question_or_a_strict_pass(self):
        old = row(turn("a"), turn("a"))
        new = row(turn("a"), turn(deferred="a"))
        values = paired(old, new, {"x"})
        self.assertEqual(values["outcomes"]["both"], ["x"])
        self.assertEqual(values["replaced_same_question"], 1)
        self.assertEqual(values["passed_without_deferral"], 0)
        self.assertEqual((values["before_repeats"], values["after_repeats"]), (1, 0))
        with self.assertRaises(ValueError):
            paired(old, new + new, {"x"})

    def test_deferral_cannot_silence_a_calendar_or_private_question(self):
        self.assertNotIn("check_out", eligible("hotel"))
        self.assertNotIn("contact", eligible("hotel"))
        self.assertIn("service", eligible("sport"))

    def test_timeout_is_reserved_but_never_reported_as_free(self):
        reserve = price("openai", dict(input_tokens=8192+1000, cache_read_tokens=0,
                                        cache_write_tokens=8192+1000, output_tokens=1024))
        call = dict(status="transport_or_format_error", usd=None, ms=10001, verification=True,
                    resolved_model=None, timeout_reserve_usd=str(reserve), bytes=1000)
        result = ledger("openai", [call])
        self.assertEqual(Decimal(result["timeout_reserve_usd"]), reserve)
        self.assertIsNone(result["total_usd"])
        with self.assertRaises(ValueError):
            ledger("openai", [dict(call, usd="0")])
        with self.assertRaises(ValueError):
            ledger("openai", [dict(call, bytes=1001)])

