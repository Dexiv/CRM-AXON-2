"""3.2.3–5, 6.3.2. Synthetic corrections, no requests outside the HTTP mocks."""
from copy import deepcopy
from functools import partial
import json
from unittest import TestCase
from unittest.mock import patch

from .core import model_transport, openai_provider as api, reasoning, validation_trace
from .test_model_transport import answer, change, packet, response
from .test_other_models import claude
from .test_pilot import meter, send
from .test_pilot_stop_reason import openai


def correction(sport=False):
    key, old, new, quote = (("kind", "class", "membership", "абонемент") if sport
                            else ("category", "Double", "Twin", "Twin"))
    field = dict(id=key, title="Вид посещения" if sport else "Категория номера",
                 type="choice", values=[old, new])
    data = packet(text="Измените на " + quote, fields=[field], facts={key: old},
                  missing=[], asked=[], instructions="", field_guidance={})
    return data, answer(changes=[change(key, new, quote)])


class Fault22(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", AXON_OPENAI_MODEL="test-model",
                                     AXON_OPENAI_API_KEY="synthetic-only"))
        self.native = self.enterContext(patch.object(api, "HTTPSConnection"))
        self.external = self.enterContext(patch("tools.other_models.HTTPSConnection"))

    def check_turn(self, data, phase, code):
        before = deepcopy(data)
        with validation_trace.capture(data) as checks:
            result = reasoning.interpret(data, model_transport.propose, priced=True,
                                         verify=partial(model_transport.review, complete=True))
        reason = "provider_error" if phase == "primary" else "verification_failed"
        self.assertEqual((result.intent, result.reason, result.patch), ("handoff", reason, {}))
        self.assertEqual(data, before)
        self.assertEqual(checks, [dict(phase=phase, code=code, fields=[])])

    def test_native_timeout_and_partial_output_never_apply_an_unverified_correction(self):
        data, update = correction()
        truncated = response(update) | dict(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        for phase in ("primary", "verification"):
            for failure, code in ((TimeoutError("private"), "timeout"), (truncated, "output_limit")):
                replies = [response(update), failure] if phase == "verification" else [failure]
                with self.subTest(phase=phase, code=code), patch.object(api, "_post", side_effect=replies) as post:
                    self.check_turn(data, phase, code)
                    self.assertEqual(post.call_count, len(replies))

    def test_untrusted_text_and_token_counts_are_not_failure_codes(self):
        data, _ = correction()
        for failure, code in ((ValueError("timeout"), "transport_failed"),
                              (openai("private"), "response_rejected"),
                              (openai() | {"error": {"message": "private"}}, "response_rejected"),
                              (openai(None) | {"output": []}, "response_rejected")):
            with self.subTest(code=code), patch.object(api, "_post", side_effect=[failure]) as post:
                self.check_turn(data, "primary", code)
                post.assert_called_once()

    def test_pilot_diagnoses_each_reading_and_blocks_a_second_send_until_next_dialogue(self):
        for vendor, http in (("openai", self.native), ("anthropic", self.external)):
            for phase in ("primary", "verification"):
                for code in ("timeout", "output_limit"):
                    with self.subTest(vendor=vendor, phase=phase, code=code):
                        self.pilot_failure(vendor, http, phase, code)

    def pilot_failure(self, vendor, http, phase, code):
        m = meter(vendor)
        m.timeout_allowance = 1
        data, update = correction(sport=True)
        good, truncated = ((openai(None), openai()) if vendor == "openai"
                           else (claude(), claude("max_tokens")))
        if vendor == "openai":
            good["output"] = response(update)["output"]
        else:
            good["content"][-1]["text"] = json.dumps(update)
        failure = TimeoutError("private") if code == "timeout" else json.dumps(truncated).encode()
        replies = [json.dumps(good).encode(), failure] if phase == "verification" else [failure]
        http.reset_mock()
        reply = http.return_value.getresponse.return_value
        reply.status = 200
        reply.read.side_effect = replies
        with patch.dict("os.environ", AXON_OPENAI_MODEL=m.model), patch.object(api, "_post", m.request):
            self.check_turn(data, phase, code)
        with self.assertRaisesRegex(ValueError, "pilot_dialogue_stopped"):
            send(m)
        self.assertEqual(http.return_value.request.call_count, len(replies))
        self.assertEqual(len(m.calls), len(replies))
        self.assertEqual(m.calls[-1]["verification"], phase == "verification")
        self.assertEqual(m.calls[-1]["failure_code"], code)
        self.assertEqual("timeout_reserve_usd" in m.calls[-1], code == "timeout")
        self.assertIsNone(m.stop)
        for value in ("private", m.key, data["text"]):
            self.assertNotIn(value, str(m.calls))
