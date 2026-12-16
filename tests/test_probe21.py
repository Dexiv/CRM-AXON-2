"""The targeted mechanism gates must be independently checkable without API access."""
from unittest import TestCase

from probe21 import assess, probes, pilot
from tools.pilot_meter import price


def sample():
    reports = {}
    for name in pilot.PANELS["core"]:
        rows = reports[name] = []
        usage = dict(input_tokens=1200, output_tokens=75, cache_read_tokens=0, cache_write_tokens=0)
        call = dict(**usage, verification=False, status="ok", resolved_model=pilot.RATES[name][0],
                    ms=100, usd=str(price(name, usage)))
        for case in probes():
            turns, flags = [], []
            hotel = case["profile"] == "hotel"
            for i, target in enumerate(case["turns"], 1):
                calls = [dict(call)]
                if i == 2:
                    calls.append(dict(call, verification=True))
                question = (target["ask"] or [None])[0]
                deferred = not hotel and i == 2
                turns.append(dict(step=i, calls=calls, checks=[{"code": "verified"}] if i == 2 else [],
                                  errors=[], mismatch=[], mode="auto", stage=target["stage"], reason=None,
                                  asked=None if deferred else question, deferred_question=question if deferred else None,
                                  quote_kgs=target.get("quote_kgs")))
                flags.append(dict(period_source=hotel and i == 3, verified_supplement=i == 2, coverage_gap=False))
            rows.append(dict(id=case["id"], profile=case["profile"], turns=turns, evidence=flags,
                             finished=True, passed=True))
    return reports


class ProbeControls(TestCase):
    def test_loss_of_source_fails_mechanism_even_if_output_matches(self):
        rows = sample()
        self.assertTrue(assess(rows)["openai"]["attempts"]["hotel_21_period"]["goal"])
        rows["openai"][0]["evidence"][2]["period_source"] = False
        self.assertFalse(assess(rows)["openai"]["attempts"]["hotel_21_period"]["goal"])

    def test_no_calls_or_unguarded_quote_cannot_pass(self):
        for changes in (dict(calls=[]), dict(quote_kgs="42"), dict(stage="review"), dict(asked="rooms")):
            rows = sample()
            rows["openai"][0]["turns"][0].update(changes)
            with self.assertRaises(ValueError):
                assess(rows)

    def test_unverified_addition_cannot_claim_two_readings(self):
        rows = sample()
        rows["anthropic"][2]["turns"][1]["calls"].pop()
        with self.assertRaises(ValueError):
            assess(rows)

    def test_a_skipped_case_is_unknown(self):
        rows = sample()
        rows["openai"].pop()
        self.assertIsNone(assess(rows)["openai"]["attempts"]["apparel_21_add"])
