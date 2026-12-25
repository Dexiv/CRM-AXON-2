"""Presentation metadata for a single interpretation, independent of permissions."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace

LANGUAGES = ("ru", "en", "ky")
VOICES = [lang + suffix for lang in (*LANGUAGES, "keep") for suffix in ("", ":price")]
PROMPT = """Return voice for presentation only. Choose en (English), ky (Kyrgyz) or ru
(Russian) by the customer's explicit preference, otherwise the current message's
language. For mixed speech follow the meaningful question, ignoring names,
product labels, borrowed words and the language of the field definitions.
Use keep for a bare number, date, code, emoji or no clear language.
Append :price for an inquiry about cost or an estimate, including an inquiry
that supplies details. Omit it when selecting, requesting service or proceeding.
This tag never implies a choice, confirmation, action or permission.
"""
_current = ContextVar("intake_voice", default=None)


def enabled():
    return _current.get() is not None


@contextmanager
def capture():
    readings = []
    token = _current.set(readings)
    try:
        yield readings
    finally:
        _current.reset(token)


def consume(answer):
    # Older adapter replies without the optional presentation hint remain valid.
    if "voice" not in answer:
        return
    value = answer.pop("voice")
    if type(value) is not str or value not in VOICES:
        raise ValueError("invalid_voice")
    readings = _current.get()
    if readings is not None and not readings:
        readings.append(value)


def attach(result, readings):
    if not readings or result.intent == "handoff":
        return result
    lang, _, purpose = readings[0].partition(":")
    return replace(result, reply_language=lang, price_inquiry=purpose == "price")
