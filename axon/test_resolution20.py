"""No real credentials or network. All model I/O stops at the transport boundary."""
from decimal import Decimal
from functools import partial
import json
from unittest import TestCase
from unittest.mock import patch

from tools import model_pilot as pilot, pilot_meter
from .core import model_transport, reasoning, validation_trace
from .test_model_transport import answer, change, packet, response
from .test_pilot import meter, send


class ResolutionTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", AXON_OPENAI_API_KEY="synthetic",
                                     AXON_OPENAI_MODEL="test-model"))
        self.post = self.enterContext(patch("axon.core.openai_provider._post"))
        self.good = answer()
        self.bad = answer(changes=[change("color", "Белый", "absent quote")])
        self.other = answer(changes=[change("color", "Красный", "Белые")])

    def run_turn(self, *results, **options):
        self.post.reset_mock()
        self.post.side_effect = [response(x) if isinstance(x, dict) else x for x in results]
        data = packet(**options)
        with validation_trace.capture(data) as events:
            result = reasoning.interpret(data, model_transport.propose, priced=True,
                                         verify=partial(model_transport.review, complete=True))
        self.checks = [e["code"] for e in events]
        self.assertLessEqual(self.post.call_count, 3)
        return result

    def test_dispute_about_one_new_field_never_commits_either_candidate(self):
        result = self.run_turn(self.good, self.other)
        self.assertEqual((result.intent, result.patch, result.ask, result.reason),
                         ("clarify", {}, "color", "disputed_field"))
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.checks, ["value_mismatch"])

    def test_correction_or_disagreement_about_scope_goes_to_human(self):
        second_field = answer(changes=[change("kind", "Розы", "розы")])
        for response2, options in [(self.other, dict(facts={"color": "Красный"}, missing=["kind"])),
                                   (second_field, {}), (answer("clarify", []), {})]:
            result = self.run_turn(self.good, response2, **options)
            self.assertEqual((result.intent, result.patch), ("handoff", {}))
            self.assertEqual(self.post.call_count, 2)

    def test_absent_primary_quote_can_be_repaired_within_existing_budget(self):
        result = self.run_turn(self.bad, self.good, self.good)
        self.assertEqual(result.patch, {"color": "Белый"})
        self.assertEqual(self.post.call_count, 3)
        self.assertEqual(self.checks, ["evidence_not_found", "verified"])
        self.assertNotIn("absent quote", str(self.post.call_args_list[1:]))

    def test_retry_is_blind_and_cannot_be_used_for_voting(self):
        for last, success in [(self.good, True), (self.other, False), (self.bad, False)]:
            result = self.run_turn(self.good, self.bad, last)
            self.assertEqual(result.intent, "update" if success else "handoff")
            self.assertEqual(self.post.call_count, 3)
            for call in self.post.call_args_list[1:]:
                request = json.loads(call.args[0])
                data = json.loads(request["input"])
                self.assertNotIn("changes", data)
                self.assertNotIn("absent quote", str(request))
                self.assertNotIn("error", data)
            self.assertIn("quotation could not be located", request["instructions"])

    def test_missing_quote_does_not_mask_a_different_field_or_value(self):
        extra = change("kind", "Розы", "absent")
        for conflicted in (answer(changes=[change("color", "Красный", "absent")]),
                           answer(changes=[*self.other["changes"], extra]),
                           answer(changes=[*self.bad["changes"], *self.good["changes"]])):
            result = self.run_turn(self.good, conflicted, self.good)
            self.assertEqual((result.intent, result.patch, self.post.call_count), ("handoff", {}, 2))
        result = self.run_turn(self.bad, self.other, self.other)
        self.assertEqual((result.intent, result.patch, self.post.call_count), ("handoff", {}, 2))
        self.assertIn("repair_conflict", self.checks)

    def test_no_retries_for_timeout_or_exhausted_repair(self):
        for calls in ((TimeoutError(),), (self.good, TimeoutError()), (self.bad, self.bad),
                      (self.bad, self.good, self.bad)):
            result = self.run_turn(*calls)
            self.assertEqual((result.intent, result.patch, self.post.call_count), ("handoff", {}, len(calls)))


class PilotSafety(TestCase):
    def test_trial_is_sealed_and_new_dialogues_come_first(self):
        cases, meta = pilot.read_suite("trial20")
        self.assertEqual((len(cases), sum(len(c["turns"]) for c in cases)), (20, 68))
        self.assertTrue(all("_20_" in c["id"] for c in cases[:8]))
        self.assertTrue(all("_19_" in c["id"] for c in cases[8:]))
        self.assertNotEqual(meta["fresh_banks"], meta["blind_banks"])
        subset, _ = pilot.read_suite("check20")
        self.assertEqual(len(subset), 4)
        self.assertEqual({c["language"] for c in subset}, {"en", "ru", "ky", "mixed"})
        self.assertTrue(all(c in cases for c in subset))

    def test_timeout_reserves_unknown_cost_and_does_not_retry(self):
        with patch.object(pilot_meter, "remote", side_effect=TimeoutError("secret")) as remote:
            m = meter()
            m.timeout_allowance = 2
            for n in range(1, 4):
                m.begin_dialogue()
                with self.assertRaises(ValueError):
                    send(m)
                self.assertEqual(remote.call_count, n)
                self.assertIsNone(m.calls[-1]["usd"])
                if n <= 2:
                    self.assertEqual(m.ledger["openai"], n * Decimal(m.calls[-1]["timeout_reserve_usd"]))
                    self.assertFalse(m.stop)
            self.assertEqual(m.stop, "provider_error")
            self.assertIsNone(m.ledger["openai"])
            self.assertNotIn("secret", str(m.calls))

    def test_deferral_requires_a_real_question_progress_and_receipt(self):
        target = dict(ask=["field"], facts={"other": 1}, mode="auto")
        audit = dict(deferred_question="field", deferred_event="prior")
        receipt = "Спасибо, учту. Остальные детали можно прислать, когда будет удобно."
        result = dict(reply=receipt, missing=["field"])
        messages = [dict(author="assistant", body=receipt)]
        args = [target, {}, "prior", "field", audit, result, messages]
        self.assertTrue(pilot.valid_deferral(*args))
        date = dict(target, ask=["check_out"])
        self.assertFalse(pilot.valid_deferral(date, {}, "prior", "check_out", dict(audit, deferred_question="check_out"),
                                             dict(result, missing=["check_out"]), messages, profile="hotel"))
        for index, bad in ((1, target["facts"]), (2, "other"), (3, None), (4, dict(audit, asked="field")),
                           (5, dict(result, reply="")), (6, [])):
            copy = list(args)
            copy[index] = bad
            self.assertFalse(pilot.valid_deferral(*copy))

