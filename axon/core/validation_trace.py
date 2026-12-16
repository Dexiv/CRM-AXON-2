"""Bounded decision codes for a single turn. No prompts, values, quotes or exceptions."""
from contextlib import contextmanager
from contextvars import ContextVar
import re

_trace = ContextVar("validation_trace", default=None)
_VALIDATION = frozenset("""
missing_year ambiguous_year unbound_year partial_date date_conflict unverified_day unverified_time
time_conflict bad_integer numeric_conflict missing_number_evidence bad_boolean invented_text
invalid_field_value bad_response invalid_intent invalid_changes invalid_question too_many_changes
invalid_change invalid_field ambiguous_evidence option_conflict partial_number unbound_number overlap
bad_integer_list list_evidence_conflict list_code_conflict incomplete_quantity_clause incomplete_withdrawal
""".split())
_CODES = _VALIDATION | frozenset("""
invalid_value request_rejected transport_failed local_capacity timeout output_limit response_rejected proposal_rejected
evidence_not_found repair_conflict verification_budget verification_unavailable verification_error
guide_verified omission_check omission_empty omission_ineligible omission_candidate omission_recovered
not_confirmed field_set_mismatch value_mismatch evidence_mismatch verified
""".split())


@contextmanager
def capture(packet):
    events = []
    ids = frozenset(f["id"] for f in packet["fields"]
                    if not f.get("private") and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", f["id"]))
    token = _trace.set((events, ids))
    try:
        yield events
    finally:
        _trace.reset(token)


def validation_code(exc):
    code = str(exc)
    return code if code in _VALIDATION else "invalid_value"


def note(phase, code, fields=()):
    current = _trace.get()
    if current is None or phase not in ("primary", "verification") or code not in _CODES:
        return
    events, ids = current
    if len(events) < 8:
        events.append({"phase": phase, "code": code,
                       "fields": sorted(k for k in ids if k in fields)[:16]})

