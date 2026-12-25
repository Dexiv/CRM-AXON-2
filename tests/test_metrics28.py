"""Offline AXON 0.28 scoring checks. Hand-made synthetic records only."""
import json
from unittest import TestCase

if __package__:
    from . import metrics28 as m
else:
    import metrics28 as m


def plan(**kw):
    return dict(dict(mode="auto", stage="intake", facts={}, ask=[]), **kw)


def observed(step, **kw):
    call = dict(ms=8, status="ok", verification=False, input_tokens=100,
                output_tokens=10, cache_write_tokens=0, cache_read_tokens=0,
                resolved_model=m.RATES["openai"][0], usd="0.000015")
    return dict(dict(step=step, mode="auto", stage="intake", ms=20, calls=[call],
                     mismatch=[], errors=[], asked=None, quote_kgs=None, checks=[]), **kw)


def score(targets, turns):
    case = dict(id="sample", profile="hotel", turns=targets)
    row = dict(id="sample", profile="hotel", turns=turns, repeat=1,
               passed=len(turns) == len(targets) and not any(t["errors"] for t in turns))
    return m.summarize("openai", [case], [row] if turns else [])


class Metrics28(TestCase):
    def test_empty_prefix(self):
        result = score([plan(mode="waiting")], [])
        self.assertEqual(result["staff"], {"sample/1":"unreached"})
        self.assertEqual(result["skipped_turns"], 1)
        self.assertIsNone(result["billing"]["total_usd"])
        self.assertIsNone(result["p95_api_ms"])
        json.dumps(result, allow_nan=False)

    def test_blocked_reply_is_not_a_measured_turn(self):
        blocked = dict(step=1, mode="blocked", errors=["reply_context"], calls=[])
        result = score([plan(), plan(mode="waiting")], [blocked])
        self.assertEqual((result["observed_turns"], result["blocked_turns"],
                          result["diagnosed_turns"], result["skipped_turns"]), (1,1,0,1))
        self.assertEqual(result["missed_handoff"], 0)
        self.assertIsNone(result["p50_turn_ms"])

    def test_staff_reason_visible_response_and_missing_request(self):
        target = plan(mode="waiting")
        t = observed(1, mode="waiting", reason="model_handoff")
        self.assertEqual(score([target],[t])["staff_confirmed"], 1)
        t["errors"] = ["visible_reply"]
        self.assertEqual(score([target],[t])["staff_confirmed"], 0)
        t["reason"] = "connect_failed"
        self.assertEqual(score([target],[t])["wrong_handoff_reason"], 1)
        t["mode"] = "auto"
        self.assertEqual(score([target],[t])["missed_handoff"], 1)

    def test_timeout_uses_larger_wire_size(self):
        c = dict(ms=31, bytes=100, wire_bytes=300, status="transport_or_format_error",
                 usd=None, failure_code="timeout", timeout_reserve_usd="0.0015735")
        t = observed(1, ms=45, mode="waiting", calls=[c], reason="interpretation_timeout",
                     errors=["unexpected_handoff"])
        result = score([plan(),plan()], [t])
        self.assertEqual(result["unexpected_handoff_with_api_error"], 1)
        self.assertEqual(result["billing"]["unknown"], 1)
        self.assertIsNone(result["billing"]["total_usd"])
        c["timeout_reserve_usd"] = "0"
        with self.assertRaises(ValueError):
            score([plan()], [t])

    def test_unknown_usage_even_with_successful_reply(self):
        t = observed(1)
        result = score([plan()], [t])
        self.assertEqual(result["billing"]["usd_per_success"], "0.00001500")
        t["calls"][0].update(usd=None, input_tokens=None)
        result = score([plan()], [t])
        self.assertIsNone(result["billing"]["usd_per_success"])
        self.assertEqual(result["strict_passed"], 1)

    def test_retention_after_loss_and_correction(self):
        targets = [plan(facts=dict(rooms=i)) for i in (2,2,2,3)]
        turns = [observed(1)] + [observed(i, mismatch=["rooms"], errors=["fields"])
                                 for i in (2,3,4)]
        result = score(targets, turns)
        self.assertEqual((result["context_loss"],result["retainable_fields"]), (1,1))
        self.assertEqual((result["correction_errors"],result["corrections"]), (1,1))

    def test_allowed_repeat_and_extra_question(self):
        targets = [plan(ask=["rooms","adults"])] * 2 + [plan(facts=dict(rooms=2))]
        turns = [observed(i, asked="rooms") for i in (1,2,3)]
        turns[-1]["errors"] = ["extra_question"]
        result = score(targets, turns)
        self.assertEqual((result["questions"],result["repeated_question"],
                          result["extra_question"],result["asked_known"]), (3,2,1,1))
        self.assertEqual(result["repeat_with_unasked_alternative"], 1)

    def test_locale_hash_and_verification(self):
        target = plan(consult="category", locale="en")
        text = json.loads(m.GUIDES.read_bytes())["hotel"]["category"]["answers"]["en"]
        guide = dict(field="category", language="en", version="test",
                     profile_digest=m.PROFILES["hotel"], body_digest=m.pilot.digest(text))
        t = observed(1, guide=guide, interpretation="consultation",
                     checks=[dict(phase="verification",code="guide_verified",fields=["category"])])
        t["calls"].append(dict(t["calls"][0], verification=True))
        self.assertEqual(score([target],[t])["strict_passed"], 1)
        target["locale"] = "ky"
        r = score([target],[t])
        self.assertEqual((r["passed"],r["strict_passed"],r["wrong_locale"]), (1,0,1))
        target["locale"] = "en"
        guide["body_digest"] = "invalid"
        self.assertEqual(score([target],[t])["strict_passed"], 0)
        guide["body_digest"] = m.pilot.digest(text)
        t["checks"] = []
        self.assertEqual(score([target],[t])["guides_strict"], 0)
