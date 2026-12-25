"""3.2.1, 3.2.5. A misplaced topic cannot silently become a field value."""
from functools import partial
import json
from unittest import TestCase
from unittest.mock import patch

from .core import model_transport as model, openai_provider, reasoning, validation_trace
from .test_model_transport import answer, packet, response

TOPIC = "kind@ru"
WRONG = answer("clarify", [], TOPIC)
GUIDE = answer("consult", [], TOPIC)


class GuideRepair(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", AXON_OPENAI_API_KEY="mock", AXON_OPENAI_MODEL="fake"))
        self.post = self.enterContext(patch.object(openai_provider, "_post"))
        self.data = packet(guides={"kind": {"scope": "Compare options", "languages": ["ru"]}})

    def run_turn(self, *outcomes):
        self.post.reset_mock()
        self.post.side_effect = [response(x) if isinstance(x, dict) else x for x in outcomes]
        with validation_trace.capture(self.data) as log:
            result = reasoning.interpret(self.data, model.propose, priced=True,
                verify=partial(model.review, complete=True), verify_consult=model.check_consultation)
        self.codes = [item["code"] for item in log]
        self.assertLessEqual(self.post.call_count, 3)
        return result

    def test_invalid_clarification_can_recover_only_with_verified_facts(self):
        result = self.run_turn(WRONG, answer(), answer())
        self.assertEqual(result.patch, {"color": "Белый"})
        self.assertEqual(self.codes, ["misplaced_guide", "verified"])
        body = json.loads(self.post.call_args_list[1].args[0])
        data = json.loads(body["input"])
        self.assertEqual(data["error"], "misplaced_guide")
        self.assertNotIn("changes", data)
        self.assertNotIn(TOPIC, body["input"])
        self.assertEqual(self.post.call_count, 3)
        failed = self.run_turn(WRONG, answer(), TimeoutError("private"))
        self.assertEqual((failed.intent, failed.patch), ("handoff", {}))

    def test_a_real_guide_still_needs_a_blind_verifier(self):
        self.data["text"] = "What varieties are available?"
        result = self.run_turn(WRONG, GUIDE, GUIDE)
        self.assertEqual((result.consult, result.patch, self.post.call_count), (TOPIC, {}, 3))
        for veto in (answer("handoff", []), answer("clarify", []), TimeoutError()):
            result = self.run_turn(WRONG, GUIDE, veto)
            self.assertEqual((result.intent, result.patch, result.consult), ("handoff", {}, ""))

    def test_no_replay_for_transport_failures_or_arbitrary_decisions(self):
        for invalid in (TimeoutError(), answer("clarify", [], "other@ru"),
                        answer("clarify", ask=TOPIC), answer("handoff", [], TOPIC)):
            with self.subTest(invalid=type(invalid).__name__):
                self.assertEqual(self.run_turn(invalid).intent, "handoff")
                self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.run_turn(WRONG, WRONG).intent, "handoff")
        self.assertEqual(self.post.call_count, 2)
        result = self.run_turn(WRONG, answer("handoff", []))
        self.assertEqual((result.reason, self.post.call_count), ("model_handoff", 2))

    def test_plain_missing_field_and_direct_staff_request_are_unaffected(self):
        result = self.run_turn(answer("clarify", [], "kind"))
        self.assertEqual((result.ask, self.post.call_count), ("kind", 1))
        self.assertEqual(self.run_turn(answer("handoff", [])).reason, "model_handoff")
        self.assertEqual(self.post.call_count, 1)

    def test_reaffirmation_must_be_explicit_and_independently_verified(self):
        self.data.update(text="Красный вместо белого. Розы оставляем.", facts={"color": "Белый", "kind": "Розы"},
                         missing=["size"], asked=["size"])
        corrected = dict(field="color", value="Красный", evidence="Красный")
        unchanged = dict(field="kind", value="Розы", evidence="Розы")
        both = answer(changes=[corrected, unchanged])
        result = self.run_turn(both, both)
        self.assertEqual(result.patch, {"color":"Красный", "kind":"Розы"})
        for call in self.post.call_args_list:
            self.assertIn("explicitly restates", json.loads(call.args[0])["instructions"])
        conflict = self.run_turn(both, answer(changes=[corrected]))
        self.assertEqual((conflict.intent, conflict.patch), ("handoff", {}))
        self.assertIn("field_set_mismatch", self.codes)
