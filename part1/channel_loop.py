"""Background work of one channel in the stand process: the Telegram poller and the channel loop.

The loop does what the core's `channel_worker <org> <channel> --send` command does in a batch, repeatedly:
`process_one` (thread, conversation, case and the assistant's turn for the next input) and `deliver_one`
(sends queued replies with the channel's credentials). Both are the core's functions with their own tenant
scope (RLS), row locks and short transactions; network calls run outside them. Before process_one the part 1
greeting (channel_greeting.handle_next) answers a /start without a model call. One loop per channel, so
nothing races inside the stand; the core's locks also protect against a second worker.

Status for the part 1 endpoint (`channels/<id>/runtime`, administrator only): times, counters and short error
codes, never message text or credentials.
"""
import threading
import re
from datetime import datetime,timezone
from dataclasses import dataclass

from telegram_poll import Poller, StatusBox, hook_forwarder, now_iso

IDLE_SECONDS = 1.0
ERROR_SECONDS = 5.0
JOIN_SECONDS = 5.0
RUNTIMES: dict = {}
_registry = threading.Lock()


@dataclass(frozen=True)
class LoopStatus:
    running: bool = False
    last_run_at: str | None = None
    last_error: str = ""
    greetings: int = 0
    processed: int = 0
    delivered: int = 0


def error_code(error: Exception) -> str:
    """Fixed categorical error only; never serialize arbitrary exception text."""
    from django.core.exceptions import ObjectDoesNotExist
    from django.db import DatabaseError
    if isinstance(error,ObjectDoesNotExist):
        return "channel_unavailable"
    if isinstance(error,ValueError) and error.args and error.args[0] in ("outbound_disabled","no_profile"):
        return error.args[0]
    if isinstance(error,DatabaseError):
        return "database_unavailable"
    if isinstance(error,TimeoutError):
        return "timeout"
    return "worker_error"


class ChannelLoop:
    def __init__(self, slug: str, channel_id, *, send: bool = True, idle: float = IDLE_SECONDS):
        self.slug, self.channel_id, self.send, self.idle = slug, channel_id, send, idle
        self.status = StatusBox(LoopStatus)

    def intake(self) -> bool:
        """The greeting for a /start, else the core's process_one for the input the greeting inspected."""
        from axon.channels.worker import process_one
        from channel_greeting import CORE, GREETED, handle_next
        outcome = handle_next(self.slug, self.channel_id)
        if outcome == GREETED:
            self.status.add("greetings")
            return True
        # Only when an input was there and is not a /start. The greeting check and process_one are two
        # transactions: with a collect window an older held /start may become ready in between and reach the
        # model once (no greeting then). Closing that fully needs a hook in the core worker.
        if outcome == CORE and process_one(self.slug, self.channel_id):
            self.status.add("processed")
            return True
        return False

    def deliver(self) -> bool:
        from axon.channels.worker import deliver_one
        if self.send and deliver_one(self.slug, self.channel_id):
            self.status.add("delivered")
            return True
        return False

    def guarded(self, part) -> tuple[bool, str]:
        """One part of a round; a failure (core refusal, database, transport) becomes a short code."""
        from django.db import connection
        try:
            return part(), ""
        except Exception as error:  # noqa: BLE001
            connection.close()  # a broken connection is reopened on the next round
            return False, error_code(error)

    def step(self) -> tuple[bool, str]:
        """One round. Intake and delivery fail separately: a stuck input never holds back queued replies."""
        took, intake_error = self.guarded(self.intake)
        sent, delivery_error = self.guarded(self.deliver)
        return took or sent, intake_error or delivery_error

    def run(self, stop: threading.Event) -> None:
        from django.db import connection
        self.status.update(running=True)
        try:
            while not stop.is_set():
                busy, error = self.step()
                self.status.update(last_run_at=now_iso(), last_error=error)
                if error:
                    stop.wait(ERROR_SECONDS)
                elif not busy:
                    stop.wait(self.idle)
        finally:
            self.status.update(running=False)
            connection.close()


class ChannelRuntime:
    """The poller (when a Telegram API is given) and the loop of one channel, started and stopped together."""

    def __init__(self, slug: str, channel_id, *, api=None, port: int | None = None, secret: str = "",
                 bot: str = "", send: bool = True, poll_seconds: int | None = None, idle: float = IDLE_SECONDS):
        self.slug, self.channel_id = slug, channel_id
        self.stop_event = threading.Event()
        self.loop = ChannelLoop(slug, channel_id, send=send, idle=idle)
        self.poller = None
        if api is not None:
            forward = hook_forwarder(port, f"/hooks/{slug}/{channel_id}", secret)
            extra = {"poll_seconds": poll_seconds} if poll_seconds else {}
            self.poller = Poller(api, forward, StatusBox(bot=bot), **extra)
        self.threads = []

    def start(self) -> None:
        targets = [("loop", self.loop.run)] + ([("poller", self.poller.run)] if self.poller else [])
        for name, target in targets:
            thread = threading.Thread(target=target, args=(self.stop_event,), daemon=True,
                                      name=f"part1-{name}-{self.channel_id}")
            thread.start()
            self.threads.append(thread)
        with _registry:
            RUNTIMES[str(self.channel_id)] = self

    def stop(self) -> bool:
        """True when every thread has ended; a thread inside a model turn or a long poll may need longer."""
        self.stop_event.set()
        for thread in self.threads:
            # The threads are daemons and end with the process in any case.
            thread.join(JOIN_SECONDS)
        with _registry:
            if RUNTIMES.get(str(self.channel_id)) is self:
                del RUNTIMES[str(self.channel_id)]
        return not any(thread.is_alive() for thread in self.threads)

    def describe(self) -> dict:
        return {"loop": self.loop.status.as_dict(),
                "telegram": self.poller.status.as_dict() if self.poller else None}


LOOP_STALE_SECONDS=90
POLL_STALE_SECONDS=360  # long poll + capped provider Retry-After; errors still show immediately


def _age(stamp,now):
    if type(stamp) is not str:
        return None
    try:
        value=datetime.fromisoformat(stamp)
        if value.tzinfo is None:
            return None
        age=(now-value).total_seconds()
        return max(0,int(age)) if age>=-5 else None
    except (ValueError,OverflowError):
        return None


def process_observation(runtime, *, local, enabled, now=None):
    """A registry entry is not a heartbeat. Outside the stand the web process
    cannot observe external worker containers; never claim they are down."""
    now=now or datetime.now(timezone.utc)
    if not enabled:
        return "disabled"
    if runtime is None:
        return "not_started" if local else "unobserved"
    if runtime.stop_event.is_set() or not runtime.threads or not runtime.threads[0].is_alive():
        return "stopped"
    if runtime.poller and len(runtime.threads)>1 and not runtime.threads[1].is_alive():
        return "degraded"
    loop=runtime.loop.status.snapshot()
    poll=runtime.poller.status.snapshot() if runtime.poller else None
    if loop.last_error or (poll and poll.last_error):
        return "degraded"
    if not loop.running or (poll and not poll.running):
        return "starting"
    age=_age(loop.last_run_at,now)
    poll_age=_age(poll.last_poll_at,now) if poll else None
    if age is None or (poll and poll_age is None):
        return "starting"
    if age>LOOP_STALE_SECONDS or (poll and poll_age>POLL_STALE_SECONDS):
        return "stale"
    return "observed"


def tenant_observation(tenant,channels,*,local):
    """Only aggregate fixed states, never serialize bot identities or IDs."""
    from collections import Counter
    with _registry:
        found={str(c["id"]):RUNTIMES.get(str(c["id"])) for c in channels}
    counts=Counter(process_observation(found[str(c["id"])],local=local,enabled=c["enabled"]) for c in channels)
    return {key:counts.get(key,0) for key in ("disabled","not_started","unobserved","stopped","starting","degraded","stale","observed")}


def runtime_status(request, tenant, channel_id) -> dict:
    """GET channels/<id>/runtime: whether this stand runs the channel, and its counters. Administrator only."""
    import os
    from django.core.exceptions import PermissionDenied
    from axon import views
    from axon.models import Channel
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    views.member(request, tenant, admin=True)
    channel = Channel.objects.get(tenant=tenant, pk=channel_id)
    with _registry:
        runtime = RUNTIMES.get(str(channel.pk))
    from django.conf import settings
    from stand_channels import model_capability,model_observations
    state=process_observation(runtime,local=settings.LOCAL,enabled=channel.enabled)
    capability=model_capability(tenant)
    observed=model_observations(tenant)
    last=(observed or {}).get("last")
    running=bool(runtime and not runtime.stop_event.is_set() and runtime.loop.status.snapshot().running
                 and runtime.threads and runtime.threads[0].is_alive())
    # Existing admin channel configuration view may display the operator-chosen
    # model id, never one taken from an audit/provider payload. New aggregate
    # operations status exposes only fixed provider/configuration buckets.
    name=os.getenv("AXON_OPENAI_MODEL","")
    if (capability["provider"]!="configured" or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:/-]{0,127}",name)
            or name.lower().startswith(("sk-","bearer","api_key")) or name==os.getenv("AXON_OPENAI_API_KEY")):
        name=None
    return {"channel_id": channel.pk, "running": running,"observation":state,"checked_at":now_iso(),
            **(runtime.describe() if runtime else {"loop":None,"telegram":None}),
            "model":{"enabled":capability["provider"]=="configured","name":name,
                     "state":capability["provider"],"last_outcome":last["outcome"] if last else None}}
