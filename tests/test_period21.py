"""Independent checks for the year binding decision."""
from copy import deepcopy
from unittest import TestCase
from period21 import assess
from test_probe21 import sample


def examples():
    rows = sample()
    for group in rows.values():
        positive = group[0]
        negative = deepcopy(positive)
        negative["id"] = "hotel_21_revoke"
        negative["evidence"][2]["period_source"] = False
        group[:] = [positive, negative]
    return rows


class PeriodChecks(TestCase):
    def test_year_must_follow_only_active_period(self):
        rows = examples()
        self.assertTrue(all(x["goal"] for x in assess(rows)["openai"]["attempts"].values()))
        for r in rows["openai"]:
            r["evidence"][2]["period_source"] = not r["evidence"][2]["period_source"]
        self.assertTrue(all(not x["goal"] for x in assess(rows)["openai"]["attempts"].values()))

    def test_unsigned_success_or_charge_cannot_pass(self):
        for change in [dict(calls=[]), dict(quote_kgs="500.00"), dict(mode="waiting"), dict(mismatch=["a"])]:
            rows = examples()
            rows["openai"][1]["turns"][2].update(change)
            with self.assertRaises(ValueError):
                assess(rows)
