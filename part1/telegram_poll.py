"""Telegram long polling for the manual stand: getUpdates, then the core's own webhook.

The stand has no public HTTPS address, so Telegram cannot call AXON's webhook. This poller asks Telegram
for updates (getUpdates with an offset) and forwards each update unchanged to the local
`hooks/<slug>/<channel>` URL with the secret header: AXON's verification, deduplication (sender:message_id)
and ChannelInput records stay exactly the core's.

Offset policy: an update is confirmed (offset = update_id + 1) only after the hook accepted it (200) or
refused it for good (400 malformed, 409 event collision, 413 too large). Any other answer (403 channel
disabled or secret mismatch, 5xx, no connection) keeps the offset, so Telegram delivers the same update
again after a backoff: nothing is dropped silently. The offset lives in memory; after a restart Telegram
redelivers the unconfirmed updates and the core's deduplication absorbs repeats.

Secrets: the bot token is part of the request path. It is never logged, and no exception that could carry
it leaves this module (errors are short codes; the original exception is discarded).
"""
import json
import re
import threading
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from typing import Callable

HOST = "api.telegram.org"
TOKEN = re.compile(r"[1-9][0-9]{0,19}:[A-Za-z0-9_-]{1,200}")
POLL_SECONDS = 20
RESPONSE_LIMIT = 1024 * 1024
MAX_BACKOFF = 60
MAX_RETRY_AFTER = 300
SKIP = (400, 409, 413)


class TelegramError(Exception):
    """A short code (network, conflict, rate_limited, token_rejected, refused, bad_response)."""

    def __init__(self, code: str, retry_after: int | None = None):
        super().__init__(code)
        self.code, self.retry_after = code, retry_after


def _classify(error_code: object) -> str:
    if error_code in (401, 404):
        return "token_rejected"
    if error_code == 409:
        return "conflict"
    if error_code == 429:
        return "rate_limited"
    return "refused"


def _retry_after(data: dict) -> int | None:
    parameters = data.get("parameters")
    value = parameters.get("retry_after") if type(parameters) is dict else None
    return value if type(value) is int and value >= 0 else None


class TelegramApi:
    """The few Bot API methods the stand needs, one HTTPS request each, no redirects or proxies."""

    def __init__(self, token: str, *, connection_factory: Callable = HTTPSConnection):
        if type(token) is not str or not TOKEN.fullmatch(token):
            raise ValueError("telegram_token")
        self._token, self._factory = token, connection_factory

    def _call(self, method: str, payload: dict, timeout: float) -> object:
        connection = None
        try:
            connection = self._factory(HOST, timeout=timeout)
            connection.request("POST", f"/bot{self._token}/{method}", body=json.dumps(payload),
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            raw = response.read(RESPONSE_LIMIT + 1)
        except (OSError, HTTPException, ValueError):
            raise TelegramError("network") from None
        finally:
            if connection is not None:
                try:
                    connection.close()
                except OSError:
                    pass
        return self._result(raw)

    @staticmethod
    def _result(raw: bytes) -> object:
        try:
            data = json.loads(raw) if len(raw) <= RESPONSE_LIMIT else None
        except ValueError:
            data = None
        if type(data) is not dict:
            raise TelegramError("bad_response")
        if data.get("ok") is True and "result" in data:
            return data["result"]
        if data.get("ok") is True:
            raise TelegramError("bad_response")
        raise TelegramError(_classify(data.get("error_code")), _retry_after(data))

    def get_me(self) -> dict:
        result = self._call("getMe", {}, 15)
        if type(result) is not dict:
            raise TelegramError("bad_response")
        return result

    def get_webhook_info(self) -> dict:
        result = self._call("getWebhookInfo", {}, 15)
        if type(result) is not dict:
            raise TelegramError("bad_response")
        return result

    def delete_webhook(self) -> None:
        # Polling and a webhook exclude each other. Pending updates are kept: the poller reads them next.
        self._call("deleteWebhook", {"drop_pending_updates": False}, 15)

    def get_updates(self, offset: int, timeout: int = POLL_SECONDS) -> list:
        result = self._call("getUpdates", {"offset": offset, "timeout": timeout, "allowed_updates": ["message"]},
                            timeout + 15)
        if type(result) is not list:
            raise TelegramError("bad_response")
        return result


def decide(status: int | None) -> str:
    """What the hook's answer means for the offset: advance, skip (permanent refusal) or retry."""
    if status == 200:
        return "advance"
    if status in SKIP:
        return "skip"
    return "retry"


def backoff(failures: int, retry_after: int | None = None) -> int:
    if retry_after:
        return min(retry_after, MAX_RETRY_AFTER)
    return min(2 ** max(failures - 1, 0), MAX_BACKOFF)


def update_id(update: object) -> int | None:
    value = update.get("update_id") if type(update) is dict else None
    return value if type(value) is int and 0 <= value < 2**63 else None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class PollStatus:
    running: bool = False
    bot: str = ""
    last_poll_at: str | None = None
    last_error: str = ""
    forwarded: int = 0
    skipped: int = 0


class StatusBox:
    """Thread-safe holder of an immutable status: readers get a snapshot, writers replace it."""

    def __init__(self, kind: type = PollStatus, **initial):
        self._lock = threading.Lock()
        self._status = kind(**initial)

    def snapshot(self):
        with self._lock:
            return self._status

    def update(self, **changes) -> None:
        with self._lock:
            self._status = replace(self._status, **changes)

    def add(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._status = replace(self._status, **{name: getattr(self._status, name) + amount})

    def as_dict(self) -> dict:
        return asdict(self.snapshot())


class Poller:
    """One getUpdates round per step; step() returns how many seconds to wait before the next one."""

    def __init__(self, api, forward: Callable[[dict], int | None], status: StatusBox, *, poll_seconds: int = POLL_SECONDS):
        self.api, self.forward, self.status = api, forward, status
        self.poll_seconds = poll_seconds
        self.offset = 0
        self.failures = 0

    def _fail(self, code: str, retry_after: int | None = None) -> int:
        self.failures += 1
        self.status.update(last_error=code)
        return backoff(self.failures, retry_after)

    def step(self, stop: threading.Event | None = None) -> int:
        try:
            updates = self.api.get_updates(self.offset, timeout=self.poll_seconds)
        except TelegramError as error:
            return self._fail(error.code, error.retry_after)
        self.status.update(last_poll_at=now_iso())
        error = ""
        for update in updates:
            key = update_id(update)
            if key is None:
                continue
            if key < self.offset:
                continue
            if stop is not None and stop.is_set():
                break  # the stand is stopping: the rest stays unconfirmed and comes again next time
            status = self.forward(update)
            outcome = decide(status)
            if outcome == "retry":
                return self._fail(f"hook_{status or 'unavailable'}")
            self.offset = key + 1
            self.status.add("forwarded" if outcome == "advance" else "skipped")
            if outcome == "skip":
                error = f"hook_{status}"
                print(f"Telegram: обновление {key} пропущено, ответ приёма {status}", flush=True)
        # Malformed updates carry no usable id: confirm past the last good one only.
        self.failures = 0
        self.status.update(last_error=error)
        return 0

    def run(self, stop: threading.Event) -> None:
        self.status.update(running=True)
        try:
            while not stop.is_set():
                try:
                    wait = self.step(stop)
                except Exception as error:  # noqa: BLE001  the type name only: a message could carry data
                    wait = self._fail(type(error).__name__)
                if wait:
                    stop.wait(wait)
        finally:
            self.status.update(running=False)


def hook_forwarder(port: int, path: str, secret: str, *, timeout: float = 30) -> Callable[[dict], int | None]:
    """POST one update to the local stand's webhook; the status code, or None without a connection."""
    def forward(update: dict) -> int | None:
        try:
            body = json.dumps(update, ensure_ascii=False).encode("utf-8")
        except (UnicodeError, ValueError):
            return 400  # cannot be encoded: a permanent refusal, skipped like the hook's own 400
        connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            connection.request("POST", path, body=body, headers={
                "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": secret})
            response = connection.getresponse()
            response.read()
            return response.status
        except (OSError, HTTPException):
            return None
        finally:
            connection.close()
    return forward
