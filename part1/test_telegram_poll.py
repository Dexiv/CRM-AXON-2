import json
import threading
import unittest

import stand  # noqa: F401  puts the CRM core on the path
from telegram_poll import (MAX_BACKOFF, Poller, StatusBox, TelegramApi, TelegramError, backoff, decide,
                           hook_forwarder, update_id)

TOKEN = "7000000001:fake_token_for_tests_only"


class FakeResponse:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def read(self, limit):
        return self.body[:limit]


class FakeConnection:
    """Records the request; answers with a prepared status and body, or raises."""
    calls = []

    def __init__(self, answer):
        self.answer = answer

    def __call__(self, host, timeout):
        FakeConnection.calls.append({"host": host, "timeout": timeout})
        return self

    def request(self, method, path, body=None, headers=None):
        FakeConnection.calls[-1].update(method=method, path=path, body=json.loads(body), headers=headers)
        if isinstance(self.answer, Exception):
            raise self.answer

    def getresponse(self):
        status, body = self.answer
        return FakeResponse(status, body if isinstance(body, bytes) else json.dumps(body).encode())

    def close(self):
        pass


def api(answer):
    FakeConnection.calls = []
    return TelegramApi(TOKEN, connection_factory=FakeConnection(answer))


class Api(unittest.TestCase):
    def test_get_updates_posts_offset_timeout_and_only_messages(self):
        updates = [{"update_id": 5, "message": {"text": "/start"}}]
        self.assertEqual(api((200, {"ok": True, "result": updates})).get_updates(5, timeout=20), updates)
        call = FakeConnection.calls[0]
        self.assertEqual((call["host"], call["method"], call["path"]), ("api.telegram.org", "POST", f"/bot{TOKEN}/getUpdates"))
        self.assertEqual(call["body"], {"offset": 5, "timeout": 20, "allowed_updates": ["message"]})
        self.assertGreater(call["timeout"], 20)

    def test_errors_are_codes_without_the_token(self):
        cases = [((409, {"ok": False, "error_code": 409, "description": "Conflict " + TOKEN}), "conflict", None),
                 ((429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 7}}), "rate_limited", 7),
                 ((401, {"ok": False, "error_code": 401}), "token_rejected", None),
                 ((404, {"ok": False, "error_code": 404}), "token_rejected", None),
                 ((400, {"ok": False, "error_code": 400}), "refused", None),
                 ((200, b"<html>"), "bad_response", None),
                 ((200, {"ok": True}), "bad_response", None),
                 (ConnectionResetError(TOKEN), "network", None),
                 (TimeoutError(), "network", None)]
        for answer, code, retry in cases:
            with self.subTest(code=code), self.assertRaises(TelegramError) as caught:
                api(answer).get_updates(0, timeout=1)
            self.assertEqual((caught.exception.code, caught.exception.retry_after), (code, retry))
            self.assertNotIn(TOKEN, str(caught.exception) + repr(caught.exception))
            self.assertIsNone(caught.exception.__cause__)

    def test_delete_webhook_keeps_pending_updates(self):
        api((200, {"ok": True, "result": True})).delete_webhook()
        self.assertEqual(FakeConnection.calls[0]["body"], {"drop_pending_updates": False})

    def test_refuses_a_malformed_token_before_any_call(self):
        for bad in ("", "abc", "123:", "0123:abc", "123:abc def"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                TelegramApi(bad)


class Decisions(unittest.TestCase):
    def test_hook_answers(self):
        self.assertEqual(decide(200), "advance")
        for status in (400, 409, 413):
            self.assertEqual(decide(status), "skip")
        for status in (403, 404, 500, 502, None):
            self.assertEqual(decide(status), "retry")

    def test_backoff_doubles_up_to_a_cap_and_honours_retry_after(self):
        self.assertEqual([backoff(n) for n in (1, 2, 3, 4)], [1, 2, 4, 8])
        self.assertEqual(backoff(30), MAX_BACKOFF)
        self.assertEqual(backoff(1, retry_after=9), 9)
        self.assertEqual(backoff(1, retry_after=10_000), 300)
        self.assertEqual(backoff(1, retry_after=0), 1)

    def test_update_id(self):
        self.assertEqual(update_id({"update_id": 12}), 12)
        for bad in ({}, {"update_id": "12"}, {"update_id": True}, {"update_id": -1}, "x"):
            self.assertIsNone(update_id(bad))


class FakeApi:
    def __init__(self, batches):
        self.batches, self.offsets = list(batches), []

    def get_updates(self, offset, timeout):
        self.offsets.append(offset)
        item = self.batches.pop(0) if self.batches else []
        if isinstance(item, Exception):
            raise item
        return item


def poller(batches, statuses):
    answers = list(statuses)
    forwarded = []

    def forward(update):
        forwarded.append(update["update_id"])
        return answers.pop(0)
    return Poller(FakeApi(batches), forward, StatusBox()), forwarded


class Polling(unittest.TestCase):
    def test_advances_past_accepted_and_skipped_updates(self):
        p, forwarded = poller([[{"update_id": 3}, {"update_id": 4}]], [200, 409])
        self.assertEqual(p.step(), 0)
        self.assertEqual((p.offset, forwarded), (5, [3, 4]))
        status = p.status.snapshot()
        self.assertEqual((status.forwarded, status.skipped, status.last_error), (1, 1, "hook_409"))
        self.assertIsNotNone(status.last_poll_at)

    def test_stops_at_an_update_the_hook_did_not_take(self):
        p, forwarded = poller([[{"update_id": 3}, {"update_id": 4}, {"update_id": 5}]], [200, 403])
        self.assertEqual(p.step(), 1)
        self.assertEqual((p.offset, forwarded), (4, [3, 4]))
        self.assertEqual(p.status.snapshot().last_error, "hook_403")

    def test_telegram_error_waits_with_backoff_and_keeps_the_offset(self):
        p, _ = poller([TelegramError("rate_limited", retry_after=6)], [])
        p.offset = 10
        self.assertEqual(p.step(), 6)
        self.assertEqual((p.offset, p.status.snapshot().last_error), (10, "rate_limited"))

    def test_malformed_update_is_skipped_without_forwarding(self):
        p, forwarded = poller([[{"message": {}}, {"update_id": 8}]], [200])
        p.step()
        self.assertEqual((p.offset, forwarded), (9, [8]))

    def test_success_clears_the_error(self):
        p, _ = poller([TelegramError("network"), []], [])
        p.step()
        self.assertEqual(p.step(), 0)
        self.assertEqual(p.status.snapshot().last_error, "")

    def test_a_stopping_stand_forwards_nothing_more(self):
        p, forwarded = poller([[{"update_id": 3}]], [200])
        stop = threading.Event()
        stop.set()
        p.step(stop)
        self.assertEqual((p.offset, forwarded), (0, []))

    def test_an_unexpected_error_is_recorded_by_type_and_the_thread_goes_on(self):
        stop = threading.Event()

        def forward(update):
            stop.set()
            raise UnicodeEncodeError("utf-8", "x", 0, 1, "secret text")
        p = Poller(FakeApi([[{"update_id": 1}]]), forward, StatusBox())
        p.run(stop)
        self.assertEqual(p.status.snapshot().last_error, "UnicodeEncodeError")

    def test_an_update_that_cannot_be_encoded_is_a_permanent_refusal(self):
        forward = hook_forwarder(1, "/hooks/x/y", "s" * 32)
        self.assertEqual(forward({"update_id": 1, "message": {"text": "\ud800"}}), 400)

    def test_run_stops_on_request(self):
        p, _ = poller([], [])
        stop = threading.Event()
        stop.set()
        p.run(stop)
        self.assertFalse(p.status.snapshot().running)


class Status(unittest.TestCase):
    def test_snapshot_is_a_copy(self):
        box = StatusBox()
        first = box.snapshot()
        box.update(forwarded=3)
        self.assertEqual((first.forwarded, box.snapshot().forwarded), (0, 3))
        self.assertEqual(box.as_dict()["forwarded"], 3)


if __name__ == "__main__":
    unittest.main()
