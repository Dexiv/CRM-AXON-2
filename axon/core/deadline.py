"""One monotonic model budget per turn, including validation and any second reading."""
from concurrent.futures import Future, wait
from contextlib import contextmanager
from contextvars import Context, ContextVar
from threading import BoundedSemaphore, Thread
from time import monotonic


TURN_SECONDS = 60
_end = ContextVar("axon_turn_deadline", default=None)
# Bound even workers blocked in DNS. Never queue a paid request for later.
_slots = BoundedSemaphore(16)


class NotSent(ValueError):
    """An adapter rejected this request locally, before transport."""


class CapacityError(ConnectionError):
    """No transport worker was acquired. No HTTP request was made."""


class TurnExpired(TimeoutError):
    """The common turn budget has elapsed, even if the socket is still active."""


class ExpiredBeforeSend(TurnExpired):
    """No time left at adapter admission."""


@contextmanager
def turn(expires_at=None):
    end = monotonic() + TURN_SECONDS
    if expires_at is not None:
        end = min(end, expires_at)
    parent = _end.get()
    token = _end.set(end if parent is None else min(parent, end))
    try:
        yield
    finally:
        _end.reset(token)


def expired():
    end = _end.get()
    return end is not None and monotonic() >= end


def remaining():
    end = _end.get()
    seconds = TURN_SECONDS if end is None else end - monotonic()
    if seconds <= 0:
        raise TurnExpired("turn_expired")
    return seconds


@turn()
def run_io(exchange):
    """Wait for at most the remaining turn, even during DNS or a trickling HTTP read.

    Only the raw HTTPS exchange runs on the worker. It cannot commit a result,
    update a meter or write a log. A blocked worker keeps its slot until it exits.
    """
    remaining()
    end = _end.get()
    result = Future()
    slots = _slots

    def perform():
        try:
            with turn(end):
                value = exchange()
        except BaseException as error:
            result.set_exception(error)
        else:
            result.set_result(value)
        finally:
            slots.release()

    if not slots.acquire(blocking=False):
        raise CapacityError("model_transport_busy")
    try:
        # Do not inherit the caller's usage, validation trace or database context.
        Thread(target=Context().run, args=(perform,), daemon=True).start()
    except BaseException:
        slots.release()
        raise
    done, _ = wait([result], timeout=remaining())
    if not done or expired():
        raise TurnExpired("turn_expired")
    return result.result()
