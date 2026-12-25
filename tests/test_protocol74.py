"""Comparison contract boundary. No model or external service."""
from unittest import TestCase
from unittest.mock import patch
from copy import deepcopy
import json

from axon.core import alternatives, model_transport
from protocol74 import decode, protocol


class IndependentReader(TestCase):
    def setUp(self):
        self.p = dict(text="What about 3 units?", instructions="", asked=[], missing=[],
                      fields=[dict(id="units", type="number", min=1, max=99, title="Units")],
                      facts=dict(units=2), field_guidance={}, today="", error="", origin="",
                      quote_intake=True, comparison=dict(fields=["units"], recent="original",
                          options={"original": {"units": 2}}, order=["original"], price_preview=True))

    def frame(self, role="set", **overrides):
        claim = dict(field="units", value="3", operation=role, evidence="3 units")
        return dict(intent="compare_en", ask="original", changes=[dict(claim, **overrides)])

    def test_arms_share_visibility_and_intent_scope(self):
        for read in [False, alternatives.READ]:
            with protocol("A"):
                a = json.loads(model_transport._request(self.p, "offline", verification=read)[0])
            with protocol("B"):
                b = json.loads(model_transport._request(self.p, "offline", verification=read)[0])
            self.assertEqual(a["input"], b["input"])
            self.assertNotEqual(a["instructions"], b["instructions"])
            props = [x["text"]["format"]["schema"]["properties"] for x in (a,b)]
            for key in ("intent","ask"):
                self.assertEqual(props[0][key], props[1][key])
            self.assertEqual("operation" in props[1]["changes"]["items"]["required"], bool(read))
            self.assertFalse(b["store"])

    def test_rejects_untrusted_fields_and_unsigned_role_conflicts(self):
        for bad in (dict(field="secret"), dict(value="-3"), dict(value="@N3"),
                    dict(role="grant"), dict(value=True), dict(extra=7)):
            with self.assertRaises(ValueError):
                decode(self.p, self.frame(**bad))

    def test_unmodified_verifier_still_rejects_false_amount_and_citation(self):
        for bad in (dict(value="9"), dict(evidence="fake")):
            with self.assertRaises(ValueError):
                alternatives._interpret(self.p, decode(self.p, self.frame(**bad)))

    def test_candidate_encodes_only_an_operation_not_a_calculation(self):
        for role, encoded in [("set","3"), ("increase","+3"), ("decrease","-3")]:
            self.assertEqual(decode(self.p, self.frame(role))["changes"][0]["value"], encoded)
        self.p["calendar"] = dict(end="units")
        self.assertEqual(decode(self.p, self.frame())["changes"][0]["value"], "@N3")

    def test_protected_paths_bypass_adapter_and_patching_cannot_leak(self):
        before = model_transport.check_comparison
        for key in ("position_only","quantity_dispute","breakdown","outside_chat","count_proof"):
            p = deepcopy(self.p)
            p["comparison"][key] = "units"
            with patch("protocol74.check_default", return_value="special"), protocol("B"):
                self.assertEqual(model_transport.check_comparison(p), "special")
        self.assertIs(model_transport.check_comparison, before)
        with self.assertRaises(RuntimeError), protocol("B"):
            raise RuntimeError
        self.assertIs(model_transport.check_comparison, before)

    def test_privacy_and_human_requests_are_preserved(self):
        for intent in ("privacy_ru", "scope_review", "handoff"):
            vote = dict(intent=intent, ask="", changes=[])
            self.assertEqual(decode(self.p,vote),vote)
