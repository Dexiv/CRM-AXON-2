"""Pure, replayable projection of *trusted* case events for two reference profiles.

No direct client/LLM input, I/O, clocks, authorization, financial or booking logic.
The writer authenticates the actor, assigns scope and sequence under a DB lock and
verifies the source before committing an event. See README.md for these boundaries.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Iterable, Mapping

from architecture.profiles.validator import fingerprint, guest_count_conflict, load_profile, valid_value, validate


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    conversation_id: str
    case_id: str
    profile: str
    version: int


@dataclass(frozen=True)
class Event:
    scope: Scope
    event_id: str
    seq: int
    kind: str
    payload: dict


@dataclass(frozen=True)
class Fact:
    value: str | int | bool
    event_id: str
    seq: int


def _empty():
    return MappingProxyType({})


@dataclass(frozen=True)
class State:
    scope: Scope
    adapter: str
    config_hash: str
    specs: Mapping[str, Mapping] = field(repr=False)
    seq: int = 0
    mode: str = "auto"
    reason: str | None = None
    fields: Mapping[str, Fact] = field(default_factory=_empty, repr=False)
    seen: Mapping[str, str] = field(default_factory=_empty, repr=False)
    offer_id: str | None = None
    expires_at: int | None = None
    consent_event: str | None = None
    checked_at: int = 0

    @property
    def consented(self) -> bool:
        """Historical consent. For a decision at time T, use live_offer as well."""
        return self.consent_event is not None


class Gap(ValueError):
    """Wait for the missing event instead of changing state."""


class Stale(ValueError):
    """Discard an obsolete result. The caller may schedule a fresh lookup."""


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def _identifier(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 128 and bool(value.strip())


def start(scope: Scope, profile_config: dict | None = None) -> State:
    _require(all(map(_identifier, (scope.tenant_id, scope.conversation_id, scope.case_id))),
             "incomplete scope")
    _require(_identifier(scope.profile) and type(scope.version) is int
             and scope.version >= 1, "invalid pinned profile")
    if profile_config is None:
        # Bundled fixtures only. The service must fetch the pinned version by
        # (tenant, profile, version) rather than trust a caller-supplied path.
        _require(scope.profile in ("hotel", "sport") and scope.version == 1,
                 "provide the published profile version")
        directory = Path(__file__).resolve().parents[1] / "profiles"
        profile_config = load_profile(directory / (scope.profile + ".json"))
    else:
        validate(profile_config)
    _require(profile_config["id"] == scope.profile, "profile mismatch")
    specs = {
        f["id"]: MappingProxyType({k: tuple(v) if type(v) is list else v
                                   for k, v in f.items()})
        for f in profile_config["fields"]
    }
    return State(scope, profile_config["adapter"], fingerprint(profile_config), MappingProxyType(specs))


def _invalidate(state: State) -> State:
    return replace(state, offer_id=None, expires_at=None, consent_event=None)


def _patch(state: State, event: Event) -> State:
    patch = event.payload
    _require(bool(patch) and patch.keys() <= state.specs.keys(), "unsupported patch")
    fields = dict(state.fields)
    changed = set()
    for key, value in patch.items():
        _require(value is None or valid_value(state.specs[key], value), "invalid field value")
        previous = fields.get(key)
        if value == (previous.value if previous else None):
            continue
        changed.add(key)
        if value is None:
            fields.pop(key)
        else:
            fields[key] = Fact(value, event.event_id, event.seq)

    if "guest_count" in changed and "guest_count" in state.fields:
        # An explicit answer can reconcile a conflicting total with the existing
        # breakdown. For a different party, ask again for every omitted component.
        previous = {k: v.value for k, v in state.fields.items()}
        # Historical field events only retained a complete conflicting breakdown.
        # Corrections of incomplete parties must name the retained facts explicitly.
        reconciled = ("guest_count" in fields and {"adults", "children_ages"} <= previous.keys()
                      and guest_count_conflict(previous)
                      and not guest_count_conflict(previous | {"guest_count": patch["guest_count"]}))
        if not reconciled:
            for key in ("adults", "children_ages"):
                if key not in patch:
                    fields.pop(key, None)
    if state.adapter == "exely" and {"check_in", "check_out"} <= fields.keys():
        if fields["check_in"].value >= fields["check_out"].value:
            # Do not silently change a stay's length or infer a year.
            if "check_in" in changed and "check_out" not in patch:
                fields.pop("check_out")
            else:
                raise ValueError("departure must follow arrival")
    if state.adapter == "sport":
        if changed & {"service", "kind"} and "session_id" not in patch:
            fields.pop("session_id", None)
        if "session_id" in fields:
            _require("kind" in fields and fields["kind"].value == "class"
                     and "service" in fields, "session needs service and class")

    # Contact and request-only extra fields concern submission, not the quote.
    submission = {k for k in changed if (k == "contact" or k.startswith("custom_"))
                  and set(state.specs[k]["required"]) == {"request"}}
    if changed - submission:
        state = _invalidate(state)
    elif submission & state.fields.keys():
        # Initial capture after consent is allowed. Replacing an existing
        # recipient requires a new confirmation but does not alter the price.
        state = replace(state, consent_event=None)
    return replace(state, fields=MappingProxyType(fields))


def missing(state: State, operation: str = "quote") -> tuple[str, ...]:
    _require(operation in ("quote", "search", "request"), "unsupported operation")
    required = tuple(k for k, f in state.specs.items() if operation in f["required"])
    if (operation != "search" and "session_id" not in required
            and "kind" in state.fields and state.fields["kind"].value == "class"):
        required += ("session_id",)
    missing_fields = tuple(key for key in required if key not in state.fields)
    if "guest_count" in state.fields and guest_count_conflict(
            {k: v.value for k, v in state.fields.items()}, state.specs):
        return ("guest_count", *missing_fields)
    return missing_fields


def live_offer(state: State, now: int) -> bool:
    return (state.mode == "auto" and state.offer_id is not None
            and state.expires_at is not None and type(now) is int
            and state.checked_at <= now < state.expires_at)


def context(state: State, *, now: int) -> dict | None:
    """Bounded structured fragment for the model. Never a permission to act."""
    if state.mode != "auto":
        return None
    live = live_offer(state, now)
    return {
        "profile": state.scope.profile,
        "version": state.scope.version,
        "fields": {k: v.value for k, v in state.fields.items()
                   if k != "contact" and not k.startswith("custom_")},
        "has_contact": "contact" in state.fields,
        "missing_for_offer": [k for k in missing(state)
                              if k != "contact" and not k.startswith("custom_")],
        "needs_private_input": any(k == "contact" or k.startswith("custom_")
                                   for k in missing(state)),
        "has_offer": live,
        "consented": live and state.consented,
    }


def apply(state: State, event: Event, *, now: int | None = None) -> State:
    """Apply one accepted event. Rejections leave the input and sequence intact."""
    return _apply(state, event, now, replay_index=None)


def _apply(state: State, event: Event, now: int | None, replay_index: dict[str, str] | None) -> State:
    """Only replay owns a private, mutable index. Public states are never modified."""
    _require(event.scope == state.scope and type(event.scope.version) is int,
             "scope mismatch")
    _require(_identifier(event.event_id) and type(event.seq) is int and event.seq > 0
             and isinstance(event.kind, str) and type(event.payload) is dict
             and all(isinstance(k, str) for k in event.payload), "invalid envelope")
    encoded = json.dumps([event.seq, event.kind, event.payload], sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    if event.event_id in state.seen:
        _require(state.seen[event.event_id] == digest, "event id collision")
        return state
    if event.seq > state.seq + 1:
        raise Gap("missing preceding event")
    if event.seq <= state.seq:
        raise Stale("sequence already occupied")
    if state.mode != "auto" and not (event.kind == "take" and state.mode == "waiting"):
        raise Stale("automation stopped")

    data = event.payload
    if event.kind in ("offer", "consent"):
        _require(type(now) is int and now >= state.checked_at, "trusted time required")
        state = replace(state, checked_at=now)
    match event.kind:
        case "fields":
            state = _patch(state, event)
        case "offer":
            _require(data.keys() == {"offer_id", "based_on", "expires_at"}
                     and _identifier(data["offer_id"]) and type(data["based_on"]) is int
                     and type(data["expires_at"]) is int, "invalid offer")
            if data["based_on"] != state.seq or data["expires_at"] <= now:
                raise Stale("old result")
            _require(not missing(state), "incomplete request")
            state = replace(state, offer_id=data["offer_id"],
                            expires_at=data["expires_at"], consent_event=None)
        case "consent":
            if data.keys() != {"offer_id"} or data["offer_id"] != state.offer_id \
                    or not live_offer(state, now):
                raise Stale("offer no longer current")
            state = replace(state, consent_event=event.event_id)
        case "invalidate":
            _require(data.keys() == {"offer_id"} and _identifier(data["offer_id"]),
                     "missing offer reference")
            if data["offer_id"] != state.offer_id:
                raise Stale("unknown offer")
            state = _invalidate(state)
        case "handoff":
            _require(data.keys() == {"reason"} and _identifier(data["reason"]),
                     "missing reason")
            state = replace(_invalidate(state), mode="waiting", reason=data["reason"])
        case "take":
            _require(not data, "unexpected payload")
            state = replace(_invalidate(state), mode="human")
        case _:
            raise ValueError("unsupported event")
    if replay_index is None:
        return replace(state, seq=event.seq, seen=MappingProxyType({**state.seen, event.event_id: digest}))
    replay_index[event.event_id] = digest
    return replace(state, seq=event.seq)


def replay(scope: Scope, history: Iterable[tuple[Event, int | None]],
           profile_config: dict | None = None) -> State:
    """Use original decision times. Do not re-run a model, search or delivery."""
    # Only the final state escapes replay. Use one index for the entire stream
    # rather than copying every previous event digest at each step.
    index: dict[str, str] = {}
    state = replace(start(scope, profile_config), seen=MappingProxyType(index))
    for event, recorded_time in history:
        state = _apply(state, event, recorded_time, replay_index=index)
    return state
