"""Exercise the diagnostic boundary without model accounts or customer data."""
from unittest import TestCase
from unittest.mock import Mock, patch

from .core import model_transport, reasoning, validation_trace as trace
from .test_model_transport import packet, change, answer, response


class ValidationTrace(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", AXON_OPENAI_API_KEY="local-test",
                                     AXON_OPENAI_MODEL="model-test"))
        self.post = self.enterContext(patch("axon.core.openai_provider._post"))

    def test_only_known_codes_and_scoped_public_identifiers(self):
        with trace.capture(packet()) as outer:
            trace.note("primary", "unknown_secret")
            trace.note("unknown_secret", "overlap")
            with trace.capture(packet(fields=[])) as inner:
                trace.note("verification", "value_mismatch", {"private", "color"})
            trace.note("verification", "value_mismatch", {"private", "color"})
        trace.note("primary", "overlap")
        self.assertEqual(outer, [dict(phase="verification", code="value_mismatch", fields=["color"])])
        self.assertEqual(inner[0]["fields"], [])
        self.assertEqual(trace.validation_code(ValueError("private")), "invalid_value")

    def test_two_readings_and_the_cause_of_failure_are_distinct(self):
        data = packet()
        first = [change("color", "Белый", "Белые")]
        for expected, other in (
            ("verified", answer()), ("not_confirmed", answer("clarify", [])),
            ("value_mismatch", answer(changes=[change("color", "Красный", "Белые")])),
            ("field_set_mismatch", answer(changes=[change("kind", "Розы", "розы")])),
            ("evidence_not_found", answer(changes=[change("color", "Белый", "private")])),
            ("overlap", answer(changes=[change("color", "Белый", "Белые розы"),
                                         change("kind", "Розы", "розы")])),
        ):
            self.post.return_value = response(other)
            with self.subTest(code=expected), trace.capture(data) as events:
                self.assertEqual(model_transport.verify_priced(data, first), expected == "verified")
                self.assertEqual([e["code"] for e in events], [expected])
                self.assertEqual(events[0]["phase"], "verification")
                self.assertNotIn("Белые", str(events))
                self.assertNotIn("private", str(events))
                if expected == "value_mismatch":
                    self.assertEqual(events[0]["fields"], ["color"])

    def test_retry_budget_is_not_a_disagreement(self):
        data = packet()
        fake = Mock(side_effect=[answer(changes=[]), answer(changes=[]), answer()])
        verify = Mock()
        with trace.capture(data) as events:
            result = reasoning.interpret(data, fake, priced=True, verify=verify)
        self.assertEqual(result.reason, "verification_failed")
        self.assertEqual([e["code"] for e in events],
                         ["invalid_changes", "invalid_changes", "verification_budget"])
        verify.assert_not_called()

    def test_failure_before_http_and_network_error_are_separate(self):
        self.post.side_effect = TimeoutError("secret")
        for text, code in [("synthetic@example.invalid", "request_rejected"), ("text", "timeout")]:
            with trace.capture(packet()) as events:
                result = reasoning.interpret(packet(text=text), model_transport.propose)
            self.assertEqual(result.reason, "provider_error")
            self.assertEqual(events, [{"phase": "primary", "code": code, "fields": []}])
        self.post.assert_called_once()

    def test_both_readings_use_quote_rules_but_do_not_share_proposals(self):
        for prompt in (model_transport._PROMPT, model_transport._VERIFY, model_transport._COMPLETE):
            self.assertIn(model_transport._QUOTES, prompt)
        data = packet()
        self.post.return_value = response(answer())
        self.assertTrue(model_transport.verify_priced(data, answer()["changes"]))
        import json
        sent = json.loads(json.loads(self.post.call_args.args[0])["input"])
        self.assertNotIn("changes", sent)
        self.assertNotIn("evidence", sent)

