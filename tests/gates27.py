"""Offline release gates for AXON 0.27. No network, credentials or paid calls."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path
import sys
from threading import Event
from unittest import TestCase, main
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from axon.core import deadline, model_transport, openai_provider as api
from axon.test_model_transport import packet, response, answer
from axon.test_other_models import claude
from axon.test_pilot import meter
from tools import other_models, pilot_meter


class Gates27(TestCase):
    def setUp(self):
        self.clients = {
            "openai": self.enterContext(patch.object(api, "HTTPSConnection")),
            "anthropic": self.enterContext(patch.object(other_models, "HTTPSConnection")),
        }

    def prepare(self, name, data, budget="0.25"):
        client = self.clients[name]
        client.reset_mock(side_effect=True)
        conn = client.return_value
        m = meter(name, budget=budget)
        reply = conn.getresponse.return_value
        reply.status = 200
        fixture = claude() if name == "anthropic" else response(answer()) | {"model": m.model}
        if name == "openai":
            fixture["usage"]["input_tokens_details"] = {"cached_tokens": 0, "cache_write_tokens": 0}
        reply.read.return_value = json.dumps(fixture).encode()
        body, _ = model_transport._request(data, m.model)
        return m, conn, body

    def test_bytes_and_usage_for_paired_messages(self):
        for name in self.clients:
            for n, char in [(2000, "a"), (2001, "ө"), (8000, "🌐"), (8000, '"')]:
                with self.subTest(provider=name, length=n, char=char):
                    data = packet(text=char * n, clarification={"text": "к" * n, "asked": "color"})
                    m, conn, body = self.prepare(name, data)
                    m.request(body, None)
                    row, = m.calls
                    conn.request.assert_called_once()
                    raw = conn.request.call_args.kwargs["body"]
                    payload = json.loads(raw)
                    actual = json.loads(payload["input"] if name == "openai" else payload["messages"][0]["content"])
                    self.assertEqual((actual["text"], actual["clarification"]), (data["text"], data["clarification"]))
                    self.assertEqual((row["bytes"], row["wire_bytes"]), (len(body), len(raw)))
                    self.assertEqual(m.ledger[name], m.spent)
                    self.assertEqual(m.spent, Decimal(row["usd"]))
                    self.assertNotIn("к" * 20, str(row))

    def test_budget_and_unpriceable_inputs_are_distinct(self):
        for name in self.clients:
            for char, reason in [("ж", "budget_reserve"), ("\x01", "unpriced_request")]:
                with self.subTest(provider=name, reason=reason):
                    data = packet(text=char * 8000, clarification={"text": char * 8000, "asked": "color"})
                    m, conn, body = self.prepare(name, data, "0.0001")
                    with self.assertRaises(deadline.NotSent):
                        m.request(body, None)
                    self.assertEqual((m.stop, m.rejected_bytes), (reason, len(body)))
                    self.assertEqual(max(len(body), m.rejected_wire_bytes) + 8192 > 100_000,
                                     reason == "unpriced_request")
                    self.clients[name].assert_not_called()
                    self.assertEqual((m.spent, m.ledger, m.calls), (0, {}, []))

    def test_transient_connect_then_timeout_reserves_only_one_request(self):
        for name in self.clients:
            with self.subTest(provider=name), deadline.turn():
                m, conn, body = self.prepare(name, packet())
                conn.connect.side_effect = [ConnectionResetError(), None]
                conn.getresponse.return_value.read.side_effect = TimeoutError("private")
                m.timeout_allowance = 1
                with self.assertRaises(api.TransportTimeout):
                    m.request(body, None)
                with self.assertRaises(deadline.NotSent):
                    m.request(body, None)
                self.assertEqual((conn.connect.call_count, conn.request.call_count), (2, 1))
                row, = m.calls
                self.assertEqual(row["failure_code"], "timeout")
                self.assertIsNone(row["usd"])
                self.assertEqual(m.spent, 0)
                bound = max(row["wire_bytes"], row["bytes"]) + 8192
                reserve = pilot_meter.price(name, dict(input_tokens=bound, output_tokens=1024,
                                                        cache_read_tokens=0, cache_write_tokens=bound))
                self.assertEqual(Decimal(row["timeout_reserve_usd"]), reserve)
                self.assertEqual(m.ledger, {name: reserve})
                self.assertNotIn("private", str(row))

    def test_concurrent_calls_do_not_spend_the_same_balance(self):
        m, conn, body = self.prepare("openai", packet())
        second = meter()
        second.ledger = m.ledger
        started, release = Event(), Event()

        def stall():
            started.set()
            self.assertTrue(release.wait(5))

        conn.connect.side_effect = stall
        with ThreadPoolExecutor(max_workers=1) as workers:
            task = workers.submit(m.request, body, None)
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaises(deadline.CapacityError):
                    second.request(body, None)
                self.assertFalse(second.calls)
            finally:
                release.set()
            task.result(timeout=5)
        conn.request.assert_called_once()
        second.request(body, None)
        self.assertEqual(m.ledger["openai"], m.spent + second.spent)
        self.assertEqual(conn.request.call_count, 2)


if __name__ == "__main__":
    main()
