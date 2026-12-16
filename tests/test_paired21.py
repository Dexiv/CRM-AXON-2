"""Independent offline controls. Never open live reports, databases or credentials."""
from copy import deepcopy
from decimal import Decimal
import json
import unittest

from paired21 import FINAL21, CANDIDATE21, FINAL20, compare, paired, pilot
from tools.pilot_meter import price


def transcript():
    """Create synthetic successful CRM transitions in the runner's on-disk format."""
    cases, inputs = pilot.read_suite("trial20")
    report = dict(**inputs, mode="live", smoke=False, clock=pilot.START.isoformat(),
                  time="2026-12-15T11:00:00+00:00", code=FINAL20, postgres="18.0",
                  rates_per_million=pilot.RATES, profiles=pilot.APPROVED_PROFILES,
                  max_calls=204, budget_per_provider="0.10", rows={}, summary=[])
    for provider in pilot.PANELS["core"]:
        rows = report["rows"][provider] = []
        usage = dict(input_tokens=1200, output_tokens=75, cache_read_tokens=0, cache_write_tokens=0)
        for case in cases:
            turns, prior = [], {}
            for i, target in enumerate(case["turns"], 1):
                call = dict(**usage, status="ok", verification=False, ms=i * 10,
                            resolved_model=pilot.RATES[provider][0], usd=str(price(provider, usage)))
                actual = dict(asked=(target["ask"] or [None])[0], fields=target["facts"],
                              mode=target["mode"], reason=target.get("handoff_reason"))
                turns.append(dict(step=i, ms=i * 10 + 1, calls=[call], errors=[], mismatch=[],
                                  asked=actual["asked"], mode=actual["mode"], stage=target["stage"],
                                  reason=actual["reason"], quote_kgs=target.get("quote_kgs"),
                                  diagnostics=pilot.dialogue_metrics.diagnose(target, actual, prior, prior)))
                prior = actual["fields"]
            rows.append(dict(id=case["id"], repeat=1, profile=case["profile"],
                             finished=True, passed=True, turns=turns))
        report["summary"].append(summary(report, provider))
    return report


def summary(report, provider, stop=None):
    rows = report["rows"][provider]
    meter = pilot.Meter(provider, None, live=True, max_calls=204, budget=Decimal("0.10"))
    meter.stop = stop
    meter.calls = [call for row in rows for t in row["turns"] for call in t["calls"]]
    meter.spent = sum((Decimal(c["usd"]) for c in meter.calls if c["usd"]), Decimal(0))
    return pilot.summarize(rows, meter, pilot.read_suite("trial20")[0], 1)


class Artifact:
    def __init__(self, report):
        self.raw = json.dumps(report).encode()

    def read_bytes(self):
        return self.raw


class Comparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = transcript()
        cls.baseline = Artifact(cls.before)

    def setUp(self):
        self.after = dict(deepcopy(self.before), code=CANDIDATE21, time="2026-12-16T11:00:00+00:00")

    def result(self):
        return compare(self.baseline, Artifact(self.after))["results"]["openai"]

    def test_final_panel_has_its_own_pinned_source_and_disclosed_cap(self):
        self.after.update(code=FINAL21, budget_per_provider="0.085")
        with self.assertRaises(ValueError):
            self.result()
        result = compare(self.baseline, Artifact(self.after), final=True)
        self.assertEqual(result["sources"]["candidate"]["budget_per_provider"], "0.085")
        self.after.update(budget_per_provider="0.1")
        with self.assertRaises(ValueError):
            compare(self.baseline, Artifact(self.after), final=True)

    def test_complete_panel_with_known_costs_and_no_output_text(self):
        self.after["rows"]["openai"][0]["turns"][0]["checks"] = ["must-never-be-printed"]
        result = self.result()
        self.assertNotIn("must-never-be-printed", json.dumps(result))
        self.assertEqual(result["baseline"], result["candidate"])
        self.assertEqual(result["paired"]["outcomes"]["both"], 20)
        stats = result["candidate"]
        self.assertEqual(stats["observed_turns"], 68)
        self.assertGreater(stats["corrections"], 0)
        self.assertGreater(stats["retainable_fields"], 0)
        self.assertGreater(stats["required_removals"], 0)
        self.assertEqual(stats["uncleared"], 0)
        self.assertEqual(stats["passed_auto"] + stats["passed_handoff"], 20)
        self.assertEqual(stats["p95_api_ms"], 40)
        self.assertEqual(stats["p95_turn_ms"], 41)
        self.assertEqual(Decimal(stats["usd_per_success"]), round(Decimal(stats["total_usd"]) / 20, 8))

    def test_unknown_charge_and_early_stop_are_not_savings(self):
        rows = self.after["rows"]["openai"]
        del rows[2:]
        rows[1].update(finished=False, passed=False)
        del rows[1]["turns"][1:]
        turn = rows[1]["turns"][0]
        turn["calls"][0] = dict(status="transport_or_format_error", verification=False,
                                ms=5000, usd=None, resolved_model=None)
        turn["errors"] = ["model_error"]
        self.after["summary"][0] = summary(self.after, "openai", stop="provider_error")
        result = self.result()
        stats = result["candidate"]
        self.assertEqual(stats["api_error_turns"], 1)
        self.assertEqual(stats["unknown_calls"], 1)
        self.assertGreater(Decimal(stats["known_subtotal_usd"]), 0)
        self.assertIsNone(stats["total_usd"])
        self.assertIsNone(stats["usd_per_success"])
        self.assertFalse(stats["complete"])
        self.assertEqual(result["paired"]["outcomes"]["unpaired"], 18)
        prefix = result["paired"]["common_clean_prefix"]
        self.assertEqual(prefix["baseline"], prefix["candidate"])
        self.assertEqual(prefix["baseline"]["turns"], 4)

    def test_different_candidate_revision_is_rejected_even_with_matching_plan(self):
        self.after["code"] = "a" * 64
        with self.assertRaisesRegex(ValueError, "invalid revision order"):
            self.result()

    def test_incompatible_runs_or_repriced_facts_are_rejected(self):
        for key, value in (("code", FINAL20), ("postgres", "17.6"), ("time", self.before["time"]),
                           ("max_calls", 205), ("budget_per_provider", "0.12"), ("clock", ""),
                           ("profiles", {}), ("fresh_banks", {}), ("suite", "check20")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                compare(self.baseline, Artifact(dict(self.after, **{key: value})))
        self.after["rows"]["openai"][0]["turns"][0]["calls"][0]["usd"] = "0"
        with self.assertRaises(ValueError):
            self.result()

    def test_recomputed_summary_does_not_conceal_forged_memory_counters(self):
        self.after["rows"]["openai"][0]["turns"][0]["diagnostics"].update(
            required_removals=1, uncleared=1)
        self.after["summary"][0] = summary(self.after, "openai")
        with self.assertRaisesRegex(ValueError, "field diagnostics"):
            self.result()

    def test_memory_loss_and_unexpected_handoff_remain_visible_outside_clean_prefix(self):
        cases = pilot.read_suite("trial20")[0]
        for row, case in zip(self.after["rows"]["openai"], cases):
            previous, target = case["turns"][-2:]
            turn = row["turns"][-1]
            if target["mode"] == "auto" and turn["diagnostics"].get("retainable_fields"):
                break
        else:
            self.fail("Missing automatic final turn with retained context")
        prior, fields = previous["facts"], target["facts"].copy()
        del fields[next(k for k in prior.keys() & fields.keys() if prior[k] == fields[k])]
        actual = dict(fields=fields, mode="waiting", asked=None, reason="model_handoff")
        turn.update(mode="waiting", asked=None, reason=actual["reason"],
                    mismatch=sorted(target["facts"].keys() - fields.keys()),
                    errors=["fields", "context_loss", "unexpected_handoff"],
                    diagnostics=pilot.dialogue_metrics.diagnose(target, actual, prior, prior))
        row["passed"] = False
        self.after["summary"][0] = summary(self.after, "openai")
        result = self.result()
        stats = result["candidate"]
        self.assertEqual(stats["unexpected_handoff"], 1)
        self.assertEqual(stats["unexpected_handoff_with_api_error"], 0)
        self.assertEqual(stats["context_loss"], 1)
        self.assertEqual(stats["dropped"], 1)
        self.assertEqual(result["paired"]["outcomes"]["baseline_only"], 1)
        self.assertEqual(result["paired"]["common_clean_prefix"]["candidate"]["turns"], 67)

    def test_paired_repeats_reset_history_and_stop_at_first_error(self):
        cases = [dict(id="x", turns=[dict(ask=["a", "b"])] * 3)]
        question = dict(asked="a", errors=[])
        baseline = [dict(id="x", repeat=n, passed=True, turns=[question] * 3) for n in (1, 2)]
        candidate = deepcopy(baseline)
        candidate[0]["turns"][1] = dict(asked=None, deferred_question="a", errors=[])
        candidate[1]["passed"] = False
        candidate[1]["turns"][1] = dict(asked=None, errors=["unexpected_handoff"])
        result = paired(baseline, candidate, cases, 2)
        prefix = result["common_clean_prefix"]
        self.assertEqual(prefix["candidate"], dict(turns=4, questions=3, repeats=1,
                                                   repeat_with_unasked_alternative=1, deferred=1))
        self.assertEqual(prefix["baseline"]["repeats"], 2)
        self.assertEqual(result["both_passed"]["candidate"]["turns"], 3)
        self.assertEqual(result["outcomes"]["baseline_only"], 1)
        with self.assertRaises(ValueError):
            paired(baseline, candidate + candidate, cases, 2)
