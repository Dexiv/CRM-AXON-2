"""The experiment must notice failures even when field extraction was correct."""
from decimal import Decimal
import json
from unittest import TestCase

from tools import model_pilot as pilot, pilot_expectations as checks
from tools.pilot_meter import Meter


class PilotExpectations(TestCase):
    def setUp(self):
        self.cases = json.loads(pilot.BANK.read_text("utf8"))["cases"]
        checks.bind(self.cases)

    def test_stage_and_reply_required_on_every_step(self):
        for case in self.cases:
            for step in case["turns"]:
                self.assertTrue(step["stage"])
                for key in step["ask"] or [None]:
                    reply = checks.expected_reply(step, key)
                    self.assertEqual(bool(reply), step["mode"] == "auto")
                    self.assertIn("visible_reply", checks.visible_errors(step, key, {}, []))

    def test_stage_and_wrong_visible_question(self):
        step = self.cases[0]["turns"][0]
        actual = dict(fields={}, asked="check_in", mode="auto", reason=None,
                      stage="offered", quote_kgs=None)
        self.assertIn("stage", pilot.grades(step, actual, {}, {}))
        reply = checks.expected_reply(step, "check_in")
        msg = {"author": "assistant", "body": reply}
        result = {"reply": reply}
        self.assertFalse(checks.visible_errors(step, "check_in", result, [msg]))
        for messages in ([msg, msg], [dict(msg, body="Всё оплачено.")]):
            self.assertIn("visible_reply", checks.visible_errors(step, "check_in", result, messages))
        self.assertIn("visible_reply", checks.visible_errors(step, "check_in", {}, [msg]))

    def test_same_sum_with_other_rate_or_terms_fails(self):
        step = self.cases[0]["turns"][-1]
        reply = checks.expected_reply(step, None)
        msg = {"author": "assistant", "body": reply}
        rate, label, terms = step["offer_check"]
        offer = dict(rate_id=rate, label=label, terms=terms, currency="KGS", simulation=True,
                     total=step["quote_kgs"])
        for key in ("rate_id", "terms", "currency", "label", "simulation"):
            result = {"offer": {**offer, key: "other"}, "reply": reply}
            self.assertEqual(checks.visible_errors(step, None, result, [msg]), ["offer_terms"])

    def test_incomplete_runs_have_no_repeat_score(self):
        meter = Meter("openai", None, live=False, max_calls=100, budget=Decimal("0.25"))
        rows = [dict(id=case["id"], turns=[dict(ms=1, errors=[], mode="auto") for _ in case["turns"]],
                     profile=case["profile"], repeat=n, finished=True,
                     passed=(i != 0 or n != 2)) for i, case in enumerate(self.cases) for n in (1, 2, 3)]
        short = [dict(rows[0], turns=rows[0]["turns"][:-1], passed=False), *rows[1:]]
        for subset, stable in ((rows, 15), (rows[:-1], None), (short, None)):
            result = pilot.summarize(subset, meter, self.cases, 3)
            self.assertEqual(result["passed_every_repeat"], stable)

