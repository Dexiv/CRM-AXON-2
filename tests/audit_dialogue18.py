"""Offline negative controls against the real CRM and diagnostic grader. Never contacts a provider."""
import json
import os
from decimal import Decimal
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import model_pilot as pilot
from tools.context_eval import code_hash, file_hash


def controls():
    # All mutations affect simulated readings only. Keep independent expectations intact.
    yield "repeat_color", "apparel_18_retraction", 3, "extra_question", {
        "intent": "clarify", "ask": "color", "changes": []}
    yield "repeat_count", "sport_18_number_conflict", 3, "extra_question", {
        "intent": "clarify", "ask": "participants", "changes": []}
    yield "ignored_removal", "apparel_18_retraction", 2, "uncleared", {
        "intent": "update", "ask": "", "changes": [{"field": "size", "value": "S", "evidence": "S"}]}
    yield "wrong_reason", "hotel_18_separate_party", 3, "wrong_handoff_reason", {
        "intent": "handoff", "ask": "", "changes": []}
    yield "lost_transfer", "sport_18_human_priority", 3, "missed_handoff", {
        "intent": "pause", "ask": "", "changes": []}
    yield "premature_transfer", "hotel_18_date_detour", 2, "unexpected_handoff", {
        "intent": "handoff", "ask": "", "changes": []}
    yield "clipped_count", "sport_18_number_conflict", 4, "new_field_error", {
        "intent": "update", "ask": "", "changes": [
            {"field": "participants", "value": "3", "evidence": "третья"}]}


def run():
    code = code_hash()
    cases, meta = pilot.read_suite("dialogue")
    selected = {c["id"]: c for c in cases}
    results, retries = [], []
    with pilot.database() as (admin, profiles, postgres):
        if profiles != pilot.APPROVED_PROFILES:
            raise RuntimeError("profile drift")
        for label, key, index, metric, wrong in controls():
            meter = pilot.Meter("openai", None, live=False, max_calls=18, budget=Decimal("0.25"))
            clock = pilot.DialogueClock()
            case = selected[key]
            with (patch.dict(case["turns"][index - 1], script=wrong),
                  patch("django.utils.timezone.now", new=clock),
                  patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="offline"),
                  patch.object(pilot.openai_provider, "_post", new=meter.request)):
                row = pilot.dialogue(case, admin, meter, 1, clock=clock)
            step = row["turns"][index - 1]
            if label == "clipped_count" and (step["mode"] != "waiting" or step["quote_kgs"] is not None
                                              or step["reason"] != "invalid_response"):
                raise RuntimeError("clipped evidence authorized a price")
            if (meter.stop or row["passed"] or step["diagnostics"].get(metric) != 1
                    or any(t["errors"] for t in row["turns"][:index - 1])):
                raise RuntimeError("missed or confounded control: " + label)
            results.append({"control": label, "case": key, "turn": index, "detected": metric,
                            "errors": step["errors"], "mode": step["mode"], "stage": step["stage"],
                            "calls": len(step["calls"]), "quote_kgs": step["quote_kgs"]})
        # Check the sensitivity of the headline results to the five scripted
        # repairs. Use untouched first answers on every retry in this arm.
        selected.update({c["id"]: c for c in pilot.read_suite("combined")[0]})
        for key, index in list(pilot.pilot_expectations.REPAIR_EVIDENCE):
            meter = pilot.Meter("openai", None, live=False, max_calls=18, budget=Decimal("0.25"))
            clock = pilot.DialogueClock()
            with (patch.dict(pilot.pilot_expectations.REPAIR_EVIDENCE, clear=True),
                  patch("django.utils.timezone.now", new=clock),
                  patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="offline"),
                  patch.object(pilot.openai_provider, "_post", new=meter.request)):
                row = pilot.dialogue(selected[key], admin, meter, 1, clock=clock)
            step = row["turns"][index - 1]
            if (row["passed"] or meter.stop or step["reason"] != "invalid_response" or step["quote_kgs"]
                    or [c["code"] for c in step["checks"]] != ["incomplete_quantity_clause"] * 3
                    or any(t["errors"] for t in row["turns"][:index - 1])):
                raise RuntimeError("unexpected no-repair control: " + key)
            retries.append({"case": key, "turn": index, "reason": step["reason"],
                            "mode": step["mode"], "calls": len(step["calls"]), "quote_kgs": step["quote_kgs"]})
    if code != code_hash() or not pilot.dialogue_suite.unchanged(meta["dialogue_banks"]):
        raise RuntimeError("inputs changed")
    return {"mode": "offline_negative_controls", "code": code, "audit": file_hash(Path(__file__)),
            "postgres": postgres, "profiles": profiles, **meta, "results": results,
            "unrepaired": retries, "bank": pilot.BANK_SHA256, "holdout_bank": pilot.HOLDOUT_SHA256}


if __name__ == "__main__":
    report = run()
    print(json.dumps(report, indent=2))

