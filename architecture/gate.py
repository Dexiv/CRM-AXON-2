"""Pure command decision for one local CRM submission; does not perform a write."""
from dataclasses import dataclass
from .memory.reducer import Scope, State, live_offer
from .profiles.validator import allowed, fingerprint


@dataclass(frozen=True)
class TicketIntent:
    scope: Scope
    offer_id: str
    consent_event: str
    expected_seq: int
    next_stage: str


def submit(state: State, profile: dict, stage: str, *, now: int, verified_offer_id: str,
           verified_seq: int, permitted: frozenset[str]) -> TicketIntent:
    """Inputs are internal server results captured under the same lock.
    The model cannot supply permissions, clock, profile, or verification.
    """
    if (fingerprint(profile) != state.config_hash
            or profile["id"] != state.scope.profile or profile["adapter"] != state.adapter
            or verified_seq != state.seq or verified_offer_id != state.offer_id
            or not live_offer(state, now) or not state.consented):
        raise ValueError("stale_or_unconfirmed")
    facts = {k:v.value for k,v in state.fields.items()}
    if "request" not in allowed(profile, stage, facts).intersection(permitted):
        raise ValueError("action_denied")
    target = next(t['to'] for t in profile['transitions']
                  if t['from']==stage and t['event']=='request_saved')
    return TicketIntent(state.scope,state.offer_id,state.consent_event,state.seq,target)

