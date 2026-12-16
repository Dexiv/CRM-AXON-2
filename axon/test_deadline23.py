"""3.2.5, 3.4.2, 6.3.2. Synthetic HTTPS only, no credentials, model or database."""
from threading import BoundedSemaphore, Event
from unittest import TestCase
from unittest.mock import patch

from tools import other_models
from .core import deadline, model_transport, openai_provider as api, reasoning, validation_trace
from .test_fault22 import correction
from .test_model_transport import response
from .test_pilot import meter, send


class ModelDeadline(TestCase):
    def setUp(self):
        self.now = 100
        self.enterContext(patch.object(deadline, "monotonic", lambda: self.now))
        self.native = self.enterContext(patch.object(api, "HTTPSConnection"))
        self.external = self.enterContext(patch.object(other_models, "HTTPSConnection"))
        self.connection = self.native.return_value
        self.reply = self.connection.getresponse.return_value
        self.reply.status = 200
        self.reply.read.return_value = b"{}"

    def test_local_refusal_never_bills_or_records_network_use(self):
        for name in ("openai", "anthropic"):
            for reason in ("capacity", "budget"):
                with self.subTest(name=name, reason=reason):
                    slots = BoundedSemaphore(1)
                    slots.acquire()
                    m = meter(name, budget="0" if reason == "budget" else "0.25")
                    calls = []
                    data, _ = correction(False)
                    token = api.usage.set(calls)
                    try:
                        with patch.dict("os.environ", AXON_OPENAI_MODEL=m.model, AXON_OPENAI_API_KEY="fixture"), \
                             patch.object(deadline, "_slots", slots), patch.object(api, "_post", new=m.request):
                            result = reasoning.interpret(data, model_transport.propose)
                        self.assertEqual(result.intent, "handoff")
                        self.assertEqual((calls, m.calls, m.ledger, m.spent), ([], [], {}, 0))
                        self.assertEqual(m.stop, "budget_reserve" if reason == "budget" else "local_capacity")
                        self.native.assert_not_called()
                        self.external.assert_not_called()
                    finally:
                        api.usage.reset(token)

    def test_nested_deadlines_and_next_turn(self):
        with deadline.turn():
            self.assertEqual(deadline.remaining(), 60)
            self.now += 55
            with deadline.turn(300):
                self.assertEqual(deadline.remaining(), 5)
            with deadline.turn(156):
                self.assertEqual(deadline.remaining(), 1)
            self.now += 5
            self.assertTrue(deadline.expired())
            with self.assertRaises(deadline.TurnExpired):
                api._post(b"{}", "fixture")
            self.native.assert_not_called()
        with deadline.turn():
            self.assertEqual(deadline.remaining(), 60)
            self.assertEqual(api._post(b"{}", "fixture"), {})

    def test_second_read_and_each_io_phase_get_only_the_remaining_time(self):
        def consume(*args, **kwargs):
            self.now += 1

        with deadline.turn():
            api._post(b"{}", "fixture")
            self.native.assert_called_once_with("api.openai.com", timeout=10)
            self.now += 55
            self.connection.connect.side_effect = consume
            self.connection.request.side_effect = consume
            self.connection.sock.settimeout.reset_mock()
            api._post(b"{}", "fixture")
            self.assertEqual(self.native.call_args.kwargs["timeout"], 5)
            self.assertEqual([c.args[0] for c in self.connection.sock.settimeout.call_args_list], [4, 3, 3])

    def test_connect_consumes_the_budget_before_post(self):
        closed = Event()
        self.connection.close.side_effect = closed.set
        self.connection.connect.side_effect = lambda: setattr(self, "now", 160)
        with deadline.turn(), self.assertRaises(deadline.TurnExpired):
            api._post(b"{}", "fixture")
        self.assertTrue(closed.wait(2))
        self.connection.request.assert_not_called()
        self.connection.close.assert_called_once()

    def test_no_charge_or_invented_call_when_verification_has_no_time_left(self):
        def verify(packet, changes):
            self.now += 60
            return model_transport.review(packet, changes, complete=True)

        self.enterContext(patch.dict("os.environ", AXON_OPENAI_MODEL="test-model",
                                     AXON_OPENAI_API_KEY="synthetic-only"))
        for sport in (False, True):
            data, update = correction(sport)
            calls = []
            token = api.usage.set(calls)
            try:
                with self.subTest(sport=sport), deadline.turn(), validation_trace.capture(data) as checks, \
                        patch.object(api, "_post", return_value=response(update)) as post:
                    result = reasoning.interpret(data, model_transport.propose, priced=True, verify=verify)
                    self.assertEqual((result.intent, result.patch), ("handoff", {}))
                    self.assertEqual(checks, [dict(phase="verification", code="timeout", fields=[])])
                    post.assert_called_once()
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(calls[0]["input_tokens"], 54)
                    m = meter()
                    with self.assertRaises(deadline.TurnExpired):
                        send(m)
                    self.assertEqual((m.calls, m.ledger), ([], {}))
            finally:
                api.usage.reset(token)

    def test_socket_timeout_has_a_separate_cause_and_no_fallback(self):
        self.connection.getresponse.side_effect = TimeoutError("private")
        m = meter()
        m.timeout_allowance = 1
        with deadline.turn(), self.assertRaises(api.TransportTimeout):
            send(m)
        row, = m.calls
        self.assertEqual(row["timeout_scope"], "socket")
        self.assertNotIn("private", str(row))
        self.connection.request.assert_called_once()
        self.external.assert_not_called()

    def test_late_http_success_cannot_escape_to_the_meter_or_trigger_a_retry(self):
        def late(*args):
            self.now += 61
            return b'{"status":"completed","usage":{"input_tokens":123}}'

        for name, factory in (("openai", self.native), ("anthropic", self.external)):
            with self.subTest(vendor=name), deadline.turn():
                m = meter(name)
                m.timeout_allowance = 1
                response = factory.return_value.getresponse.return_value
                response.status = 200
                response.read.side_effect = late
                with self.assertRaises(api.TransportTimeout):
                    send(m)
                self.assertTrue(m.timed_out)
                row, = m.calls
                self.assertEqual(row["failure_code"], "timeout")
                self.assertEqual(row["timeout_scope"], "turn")
                self.assertIsNone(row["input_tokens"])
                self.assertIsNone(row["usd"])
                self.assertIn("timeout_reserve_usd", row)
                self.assertNotIn(m.key, str(row))
            with self.assertRaisesRegex(ValueError, "pilot_dialogue_stopped"):
                send(m)
            factory.return_value.request.assert_called_once()

    def test_stalled_read_does_not_hold_caller_or_inherit_its_usage_context(self):
        reading, release, closed = Event(), Event(), Event()
        seen = []

        def stalled(*args):
            seen.append((api.usage.get(), deadline.remaining()))
            reading.set()
            release.wait(3)
            return b"{}"

        def timeout(futures, timeout):
            self.assertTrue(reading.wait(2))
            self.assertEqual(timeout, 2)
            self.now += 2
            return set(), set(futures)

        self.reply.read.side_effect = stalled
        self.connection.close.side_effect = closed.set
        slots = BoundedSemaphore(1)
        with patch.object(deadline, "_slots", slots), patch.object(deadline, "wait", timeout):
            token = api.usage.set([])
            try:
                with deadline.turn(102), self.assertRaises(deadline.TurnExpired):
                    api._post(b"{}", "fixture")
                self.assertEqual(seen, [(None, 2)])
                self.connection.sock.shutdown.assert_called_once()
                with self.assertRaisesRegex(ConnectionError, "model_transport_busy"):
                    api._post(b"{}", "fixture")
                self.native.assert_called_once()
            finally:
                api.usage.reset(token)
                release.set()
                self.assertTrue(closed.wait(2))
                self.assertTrue(slots.acquire(timeout=2))
                slots.release()
