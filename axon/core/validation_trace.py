"""Bounded decision codes for a single turn. No prompts, values, quotes or exceptions."""
from contextlib import contextmanager
from contextvars import ContextVar
import re

_trace = ContextVar("validation_trace", default=None)
_VALIDATION = frozenset("""
missing_year ambiguous_year unbound_year partial_date date_conflict unverified_day unverified_time
day_offset weekday past duration_start duration date_evidence window period invalid_date relative_day
time_conflict bad_integer numeric_conflict missing_number_evidence bad_boolean invented_text
invalid_field_value bad_response invalid_intent invalid_changes invalid_question too_many_changes
invalid_change invalid_field ambiguous_evidence option_conflict partial_number unbound_number overlap
bad_integer_list list_evidence_conflict list_code_conflict incomplete_quantity_clause incomplete_withdrawal
""".split())
_CODES = _VALIDATION | frozenset("""
date_absolute date_relative date_shift period_shift invalid_shift invalid_target invalid_evidence invalid_quantity same_weekday
invalid_format target_mismatch intent_mismatch
number_set number_delta operation_mismatch reference_hint current_check current_verified estimate_equivalent
invalid_value misplaced_guide request_rejected transport_failed connect_failed permanent_connect reconnect local_capacity timeout output_limit response_rejected proposal_rejected
evidence_not_found repair_conflict verification_budget verification_unavailable verification_error
guide_verified omission_check omission_empty omission_ineligible omission_candidate omission_recovered
statement_check statement_verified statement_deferred statement_withheld statement_abstained
candidate_reported candidate_undecided candidate_withheld
topic_check topic_related topic_deferred topic_withheld topic_abstained
period_check period_reopened period_abstained
not_confirmed field_set_mismatch value_mismatch evidence_mismatch verified known_repeat
attribute_check attribute_verified preview_conflict preview_unresolved
attribute_format attribute_uncertain attribute_role attribute_value attribute_span attribute_extra_quantity
group_check group_verified group_disputed choice_overlap choice_repaired
pair_check pair_verified pair_partial pair_evidence pair_uncertain pair_mismatch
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


def codes_only(checks):
    return [{"phase": item["phase"], "code": item["code"]} for item in checks[:8]
            if item.get("phase") in ("primary", "verification") and item.get("code") in _CODES]


def note(phase, code, fields=()):
    current = _trace.get()
    if current is None or phase not in ("primary", "verification") or code not in _CODES:
        return
    events, ids = current
    if len(events) < 8:
        events.append({"phase": phase, "code": code,
                       "fields": sorted(k for k in ids if k in fields)[:16]})

