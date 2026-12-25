"""Responses API transport. Payload screening is heuristic. store=False cannot guarantee zero retention."""
from contextlib import closing, suppress
from contextvars import ContextVar
from http.client import HTTPResponse, HTTPSConnection
from datetime import date
import errno
import json
import re
import socket
import ssl
import unicodedata

from . import deadline
from .limits import MESSAGE_CHARS

# Preserve the original cap for schema, settings, instructions and other metadata.
_MAX_REQUEST = 24 * 1024
_WIRE_LIMIT = 192 * 1024
usage = ContextVar("axon_model_usage", default=None)
_MAX_RESPONSE = 64 * 1024
_SOCKET_SECONDS = 10
_READ_SECONDS = 20
_CONTACT = re.compile(
    r"@|https?://|www\.|t\.me/|wa\.me/|(?:\d[\s().+/_–—-]*){6}\d|"
    r"\b(?:парол\w*|паспорт\w*|адрес\w*|телефон\w*|почт\w*|password|phone|email|"
    r"passport|address|bearer|api[_ -]?key)\b|sk-[\w-]{12,}", re.I
)
_CALENDAR = re.compile(r"(?<![\d+])(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|"
                       r"([0-9]{1,2})([./])([0-9]{1,2})\2([0-9]{4}))(?!\d)")
_PERIOD = re.compile(r"(?<!\w)([0-9]{2})\.([0-9]{2})\s*[–—]\s*"
                     r"([0-9]{2})\.([0-9]{2})(?!\w|\.\d)")


class _TransientConnect(deadline.ConnectFailed):
    """Temporary failure inside connect(), before request() is entered."""


_NETWORK_ERRORS = frozenset(getattr(errno, k) for k in (
    "ECONNABORTED", "ECONNRESET", "ECONNREFUSED", "ETIMEDOUT", "ENETUNREACH",
    "EHOSTUNREACH", "ENETDOWN", "ENETRESET") if hasattr(errno, k))
_WINSOCK_ERRORS = {10050, 10051, 10052, 10053, 10054, 10060, 10061, 10065}


def _connect_error(exc):
    # Interpret socket codes only inside connect(). Never unwrap TLS failures.
    if isinstance(exc, (ssl.SSLError, PermissionError)):
        return deadline.PermanentConnect
    if isinstance(exc, socket.gaierror):
        return _TransientConnect if exc.errno == socket.EAI_AGAIN else deadline.PermanentConnect
    if (isinstance(exc, (TimeoutError, ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError))
            or exc.errno in _NETWORK_ERRORS or getattr(exc, "winerror", None) in _WINSOCK_ERRORS):
        return _TransientConnect
    return deadline.ConnectFailed


class TransportTimeout(ValueError):
    """A transport adapter observed a timeout and discarded the original error."""


class OutputLimit(ValueError):
    """Provider explicitly reported truncation at the output limit."""


def _require(condition):
    if not condition:
        raise ValueError("provider_rejected")


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _unique(pairs):
    data = dict(pairs)
    _require(len(data) == len(pairs))
    return data


def check_wire_size(body, user_input):
    """Allow only actual conversation text to expand the metadata budget.

    The user object is itself a JSON string inside the provider request. Charge
    its exact twice-escaped UTF-8 size, including an optional earlier utterance
    and disjoint verbatim segments used to repair a clipped citation.
    """
    if len(body) <= _MAX_REQUEST:
        return
    _require(len(body) <= _WIRE_LIMIT)
    packet = json.loads(user_input, object_pairs_hook=_unique)
    _require(type(packet) is dict)
    prior = packet.get("clarification") or {}
    segments = packet.get("quantity_clauses", [])
    _require(type(prior) is dict and type(segments) is list and len(segments) <= 8)
    strings = [packet.get("text"), prior.get("text", ""), *segments]
    _require(all(type(s) is str and len(s) <= MESSAGE_CHARS for s in strings))
    _require(sum(map(len, segments)) <= len(strings[0]))
    if packet.get("previous") is not None:
        history = packet["previous"]
        _require(not prior and not segments and type(history) is str
                 and len(history) <= 2 * MESSAGE_CHARS + 1)
        strings.append(history)
    extra = sum(len(_json(_json(s)[1:-1]).encode("utf-8")) - 2 for s in strings)
    _require(len(body) <= _MAX_REQUEST + extra)


class PrivateText(ValueError):
    """The wire screen detected contact or credential material."""


def _public_text(value):
    # Normalize only for screening. Evidence offsets always refer to the original string.
    normalized = unicodedata.normalize("NFKC", value)
    screened = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    def calendar_day(match):
        # Mask only a complete, valid calendar date for contact screening.
        if re.search(r"\+[\d\s()./_–—-]*$", screened[:match.start()]):
            return match.group()
        if match[1]:
            date(int(match[4]), int(match[3]), int(match[1]))
        else:
            date.fromisoformat(match.group())
        return "DATE"

    def calendar_range(match):
        # A compact DD.MM–DD.MM can resemble eight phone digits. Only mask
        # two valid dates separated by a typographic dash and isolated from
        # any possible continuation of a phone number. Never infer a year.
        if (re.search(r"[+\d][\s()./_–—-]*$", match.string[:match.start()])
                or re.match(r"[\s()./_–—-]*[+\d]", match.string[match.end():])):
            return match[0]
        date(2000, int(match[2]), int(match[1]))
        date(2000, int(match[4]), int(match[3]))
        return "PERIOD"

    masked = _CALENDAR.sub(calendar_day, screened)
    if _CONTACT.search(_PERIOD.sub(calendar_range, masked)):
        raise PrivateText("provider_rejected")
    return value


@deadline.turn()
def _exchange(factory, host, path, headers, body, *, read_error=False):
    sock = None

    def send_once():
        nonlocal sock
        with closing(factory(host, timeout=min(_SOCKET_SECONDS, deadline.remaining()))) as connection:
            # DNS and TLS can consume the remaining time. Check before sending the body.
            # Retry only a failed connection. Once request() starts even a
            # timeout is an unknown outcome, never permission to resend.
            try:
                connection.connect()
            except deadline.TurnExpired:
                raise
            except OSError as exc:
                raise _connect_error(exc)("connect_failed") from None
            sock = connection.sock
            sock.settimeout(min(_SOCKET_SECONDS, deadline.remaining()))
            connection.request("POST", path, body=body, headers=headers)
            sock.settimeout(min(_READ_SECONDS, deadline.remaining()))
            with closing(connection.getresponse()) as reply:
                sock.settimeout(min(_READ_SECONDS, deadline.remaining()))
                _require(read_error or reply.status == 200)
                raw = reply.read(_MAX_RESPONSE + 1)
                deadline.remaining()
                _require(len(raw) <= _MAX_RESPONSE)
                # A bounded read can return a parseable prefix on premature EOF.
                # HTTPResponse tracks the unread portion of Content-Length.
                if isinstance(reply, HTTPResponse):
                    _require(reply.length in (None, 0))
                return reply.status, raw

    try:
        try:
            return deadline.run_io(send_once)
        except _TransientConnect:
            if not deadline.take_reconnect():
                raise
            return deadline.run_io(send_once)
    except deadline.TurnExpired:
        # Interrupt a read if possible. DNS may still be blocked before connect().
        if sock is not None:
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
        raise


def _post_http(body, key):
    # http.client does not follow redirects or use environment-configured proxies.
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    _, raw = _exchange(HTTPSConnection, "api.openai.com", "/v1/responses", headers, body)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


# The application dispatch hook can be instrumented independently of HTTP.
_post = _post_http


def _answer(response, expected=("intent", "changes"), *, optional=()):
    details = response.get("incomplete_details")
    if (response.get("status") == "incomplete" and response.get("error") is None
            and type(details) is dict and details.get("reason") == "max_output_tokens"):
        raise OutputLimit("provider_rejected")
    _require(response.get("status") == "completed" and not response.get("error"))
    output = response["output"]
    _require(type(output) is list and all(x["type"] in ("reasoning", "message") for x in output))
    message, = [x for x in output if x["type"] == "message"]
    _require(message["role"] == "assistant" and message["status"] == "completed")
    part, = message["content"]
    _require(part["type"] == "output_text" and type(part["text"]) is str)
    answer = json.loads(part["text"], object_pairs_hook=_unique)
    _require(type(answer) is dict and set(expected) <= answer.keys() <= set(expected).union(optional))
    return answer


def provide(context):
    """Legacy simulator compatibility entry point. The model workflow calls model_transport.propose."""
    from ..lab.quote_provider import provide as legacy
    return legacy(context)

