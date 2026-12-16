"""3.2.1, 3.2.5, 6.1. Independent failures must remain visible in pilot summaries."""
from copy import deepcopy
from itertools import product
import json
from unittest import TestCase

from tools.dialogue_metrics import diagnose, summarize


def turn(*, target=None, fields=None, before=None, prior=None, ask=(), asked=None,
         expected_mode="auto", mode="auto", reason=None, **extra):
    expected = dict(facts=target or {}, mode=expected_mode, ask=ask, **extra)
    actual = dict(fields=fields or {}, mode=mode, asked=asked, reason=reason)
    return {"asked": asked, "diagnostics": diagnose(expected, actual, before or {}, prior or {})}


def report(*turns):
    rows = [{"profile": "lab", "turns": turns}]
    return summarize(rows, rows, 1)["overall"]


class TransitionMetrics(TestCase):
    def test_each_mismatch_of_a_required_value_has_exactly_one_transition_category(self):
        def snapshot(value):
            return {} if value is None else {"k": value}

        categories = ("new_field_error", "context_loss", "missed_correction",
                      "wrong_correction", "persisting_field_errors")
        values = (None, False, 0, "0", 1, "red")
        for old, before, target, actual in product(values, repeat=4):
            counts = turn(prior=snapshot(old), before=snapshot(before),
                          target=snapshot(target), fields=snapshot(actual))["diagnostics"]
            self.assertEqual(counts.get("dropped", 0) + counts.get("overwritten", 0),
                             counts.get("context_loss", 0))
            if target is not None:
                mismatch = type(target) is not type(actual) or target != actual
                self.assertEqual(sum(counts.get(key, 0) for key in categories), int(mismatch),
                                 (old, before, target, actual))

    def test_loss_is_new_damage_to_a_previously_correct_typed_value(self):
        initial = {"a": False, "b": 1, "c": "1", "d": 4}
        broken = {"a": 0, "c": "1", "d": 4}
        first = turn(target=initial, fields=broken, before=initial, prior=initial)
        second = turn(target=initial, fields=broken, before=broken, prior=initial)
        result = report(first, second)
        self.assertEqual(result["counts"]["retainable_fields"], 6)
        self.assertEqual(result["counts"]["dropped"], 1)
        self.assertEqual(result["counts"]["overwritten"], 1)
        self.assertEqual(result["counts"]["context_loss"], 2)
        self.assertEqual(result["rates"]["context_loss"], 0.333333)
        self.assertEqual(result["counts"]["persisting_field_errors"], 2)
        self.assertNotIn("context_loss", second["diagnostics"])

    def test_distinguishes_corrections_from_preservation_and_removal(self):
        before = {"one": 1, "two": 2, "three": 3, "four": 4, "reset": 5, "removed": 6}
        target = {"one": 8, "two": 8, "three": 8, "four": 8, "added": 9}
        actual = {"one": 1, "two": 4, "four": 8, "reset": 5, "invented": 10}
        result = report(turn(target=target, fields=actual, before=before, prior=before))
        self.assertEqual(result["counts"]["corrections"], 4)
        self.assertEqual(result["rates"]["missed_correction"], 0.5)
        self.assertEqual(result["rates"]["wrong_correction"], 0.25)
        self.assertEqual(result["rates"]["uncleared"], 0.5)
        self.assertEqual(result["rates"]["new_field_error"], 1)
        self.assertEqual(result["rates"]["unexpected_field_turn"], 1)
        self.assertIsNone(result["rates"]["context_loss"])

    def test_bad_extra_field_is_new_only_once_and_not_an_overdue_reset(self):
        wrong = {"other": 3}
        steps = [turn(fields=wrong), turn(fields=wrong, before=wrong),
                 turn(fields=wrong, before=wrong, prior=wrong)]
        totals = report(*steps)["counts"]
        self.assertEqual(totals["unexpected_field_turn"], 1)
        self.assertEqual(totals["uncleared"], 1)

    def test_repeating_an_allowed_question_is_not_itself_an_error(self):
        steps = [turn(ask=["x", "y"], asked="y"), turn(), turn(ask=["y"], asked="y"),
                 turn(target={"y": 2}, fields={"y": 2}, asked="y"),
                 turn(ask=["z"], asked="x"), turn(ask=["z"])]
        result = report(*steps)
        self.assertEqual(result["counts"]["questions"], 4)
        self.assertEqual(result["rates"]["repeated_question"], 0.5)
        self.assertEqual(result["rates"]["extra_question"], 0.5)
        self.assertEqual(result["rates"]["asked_known"], 0.25)
        self.assertEqual(result["rates"]["missing_question"], 0.25)

    def test_reason_is_scored_only_for_matched_handoffs(self):
        waiting = dict(expected_mode="waiting", mode="waiting")
        result = report(turn(**waiting, reason="model_handoff"),
                        turn(**waiting, reason="case_scope_review", handoff_reason="case_scope_review"),
                        turn(**waiting, reason="provider_error"), turn(expected_mode="waiting"),
                        turn(mode="waiting"), turn())
        self.assertEqual(result["rates"]["missed_handoff"], 0.25)
        self.assertEqual(result["rates"]["unexpected_handoff"], 0.5)
        self.assertEqual(result["rates"]["wrong_handoff_reason"], 0.333333)

    def test_early_exit_legacy_step_unstarted_profile_and_separate_repetitions(self):
        cases = [{"profile": "a", "turns": [{}] * 3}, {"profile": "b", "turns": [{}]}]
        rows = [{"profile": "a", "turns": [turn(asked="x")]},
                {"profile": "a", "turns": [turn(asked="x"), {"errors": ["fields"]}]}]
        snapshot = deepcopy(rows)
        result = summarize(rows, cases, 2)
        self.assertEqual(result["overall"]["coverage"],
                         {"planned_turns": 8, "observed_turns": 3, "skipped_turns": 5, "diagnosed_turns": 2})
        self.assertEqual(result["by_profile"]["a"]["rates"]["repeated_question"], 0)
        self.assertEqual(result["by_profile"]["b"]["coverage"]["skipped_turns"], 2)
        self.assertTrue(all(v is None for v in result["by_profile"]["b"]["rates"].values()))
        self.assertEqual(rows, snapshot)

    def test_result_has_no_quotes_fields_or_values_and_never_depends_on_scripts(self):
        expected = dict(facts={"field-id": "target-value"}, ask=[], mode="auto",
                        text="hidden-input", script={"intent": "pause"})
        actual = dict(fields={"field-id": "actual-value"}, mode="auto", asked="private-id",
                      reason="private-detail")
        diagnostic = diagnose(expected, actual, {}, {})
        self.assertEqual(diagnostic, diagnose(dict(expected, script=None), actual, {}, {}))
        data = json.dumps(report({"diagnostics": diagnostic, "asked": actual["asked"]}), allow_nan=False)
        for value in ("field-id", "target-value", "hidden-input", "actual-value", "private-id", "private-detail"):
            self.assertNotIn(value, data)

    def test_denominator_contract_and_weighted_totals(self):
        rows = [{"profile": "a", "turns": [turn(asked="wrong")]},
                {"profile": "b", "turns": [turn(ask=["x"], asked="x")] * 3}]
        result = summarize(rows, rows, 1)
        self.assertEqual(result["overall"]["rates"]["extra_question"], 0.25)
        for section in (result["overall"], *result["by_profile"].values()):
            for metric, unit in result["denominators"].items():
                value, total = section["counts"][metric], section["counts"][unit]
                self.assertLessEqual(value, total)
                self.assertEqual(section["rates"][metric], round(value / total, 6) if total else None)
