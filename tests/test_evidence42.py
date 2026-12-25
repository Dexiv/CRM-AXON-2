"""No paid calls. Costs on incomplete output must stay in the ledger."""
from decimal import Decimal
from unittest import TestCase

from evidence42 import ledger


class Evidence42(TestCase):
    def setUp(self):
        self.plan = dict(max_calls=1, remaining=dict(anthropic="0.010"),
                         rates=dict(anthropic=["sample","0.10","0.50","0.01","0.125"]),
                         models=dict(anthropic="sample"), caps=dict(anthropic=2048))
        self.call = dict(status="output_limit", stop_reason="max_tokens", failure_code="output_limit",
                         output_cap=2048, input_tokens=1000, output_tokens=2048, cache_read_tokens=0,
                         cache_write_tokens=0, usd="0.001124", resolved_model="sample", ms=100,
                         verification=False, bytes=8000, wire_bytes=8001)

    def test_incomplete_still_charged(self):
        self.assertEqual(ledger(self.plan,"anthropic",[self.call],True),Decimal("0.001124"))

    def test_wrong_reason_amount_or_limit(self):
        for edit in (dict(stop_reason="end_turn"),dict(status="ok"),dict(usd="0"),
                     dict(output_tokens=2049),dict(output_cap=1024),dict(status="timeout")):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                ledger(self.plan,"anthropic",[self.call|edit],True)

    def test_requires_headroom_before_call(self):
        self.plan["remaining"]["anthropic"]="0.002"
        with self.assertRaises(ValueError):
            ledger(self.plan,"anthropic",[self.call],True)

