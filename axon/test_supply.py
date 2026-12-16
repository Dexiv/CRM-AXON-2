import json
from pathlib import Path
from unittest import TestCase

from axon import campaigns, supply


ROOT = Path(__file__).resolve().parent


def profile(name):
    data = json.loads((ROOT.parent / "architecture" / "profiles" / f"{name}.json").read_text("utf8"))
    data["id"] = "custom"
    return data


class HotelSupply(TestCase):
    def setUp(self):
        self.profile = profile("hotel")
        self.catalog = supply.fixtures("hotel")
        self.policy = json.loads((ROOT / "campaigns" / "sample.json").read_text("utf8"))
        self.facts = dict(check_in="2026-12-31", check_out="2027-01-04", adults=2,
                          children_ages="none", rooms=1, category="Twin")

    def find(self, **patch):
        return supply.lookup(self.profile, self.catalog, self.facts | patch)

    def test_packages_cover_the_entire_stay_and_nightly_rates_accumulate(self):
        supply.validate(self.profile, self.policy, self.catalog)
        for n, total in [(1, "12000.00"), (2, "20000.00"), (4, "32000.00")]:
            end = f"2027-01-0{n}"
            found = self.find(check_out=end)
            self.assertEqual(found["ny-package"]["total"], total)
            self.assertEqual(found["rate-a"]["total"], f"{5000 * n}.00")
            self.assertEqual(found["retreat-pass"]["total"], f"{4000 * n}.00")
            result = campaigns.decide(self.policy, check_in="2026-12-31", check_out=end,
                                      rate_ids=list(found), as_of="2026-12-01")
            self.assertEqual(result.rates, ("ny-package",))
        self.assertNotIn("ny-package", self.find(check_out="2027-01-03"))

    def test_package_terms_are_bound_to_selected_duration(self):
        row = self.catalog["ny-package"]
        for nights, contents in [(1, "банкет и бранч"), (2, "обед и ужин 1 января"),
                                 (4, "обеды и ужины с 1 по 3 января")]:
            found = self.find(check_out=f"2027-01-0{nights}")["ny-package"]
            self.assertIn(contents, found["terms"])
            self.assertEqual(found["terms"], row["terms"] + " " + row["package_terms"][str(nights)])
        del row["package_terms"]
        self.assertEqual(self.find()["ny-package"]["terms"], row["terms"])

    def test_incomplete_or_extraneous_package_terms_are_rejected(self):
        row = self.catalog["ny-package"]
        original = row["package_terms"]
        for broken in [None, {"1": "Банкет"}, original | {"2": ""}, original | {"3": "Обед"}]:
            row["package_terms"] = broken
            with self.subTest(broken=broken), self.assertRaisesRegex(ValueError, "package_terms"):
                supply.validate(self.profile, self.policy, self.catalog)
        row["package_terms"] = original
        self.catalog["rate-a"]["package_terms"] = original
        with self.assertRaisesRegex(ValueError, "hotel_fields"):
            supply.validate(self.profile, self.policy, self.catalog)

    def test_only_exact_room_and_guest_composition(self):
        for patch in [{"rooms": 2}, {"rooms": True}, {"children_ages": "5"},
                      {"adults": 1}, {"category": "Double"}]:
            self.assertEqual(self.find(**patch), {})
        original = self.find()
        del self.facts["category"]
        self.assertEqual(self.find(contact="ignored"), original)
        del self.facts["children_ages"]
        self.assertEqual(self.find(), {})

    def test_closed_nights_and_stock(self):
        self.assertEqual(self.find(check_in="2027-03-14", check_out="2027-03-16"), {})
        self.assertTrue(self.find(check_in="2027-03-14", check_out="2027-03-15"))
        self.catalog["ny-package"]["stock"] = 0
        self.assertNotIn("ny-package", self.find())
        self.assertEqual(supply.fixtures("hotel")["ny-package"]["stock"], 1)

    def test_money_format_and_stock_validation(self):
        row = self.catalog["rate-a"]
        row["nightly"] = "123.45"
        self.assertEqual(self.find()["rate-a"]["total"], "493.80")
        for patch in [{"nightly": "1e3"}, {"nightly": "-0.10"}, {"nightly": "1.001"},
                      {"nightly": 7.00}, {"nightly": "NaN"}, {"stock": True}, {"stock": -1},
                      {"category": "Unknown"}, {"stop_dates": ["2027-02-29"]}, {"extra": 1}]:
            self.catalog["rate-a"] = row | patch
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                supply.validate(self.profile, self.policy, self.catalog)

    def test_mismatched_profile_or_policy(self):
        for p, c in [(self.profile | {"currency": "USD"}, self.catalog),
                     (self.profile, self.catalog | {"extra": self.catalog["rate-a"]}),
                     (self.profile, {"rate-a": self.catalog["rate-a"]})]:
            with self.assertRaises(ValueError):
                supply.validate(p, self.policy, c)
        del self.catalog["ny-package"]["packages"]["1"]
        del self.catalog["ny-package"]["package_terms"]["1"]
        with self.assertRaisesRegex(ValueError, "missing_package_price"):
            supply.validate(self.profile, self.policy, self.catalog)
        fixed = self.policy["campaigns"][0]
        fixed.update(stay="exact", until="2027-01-03")
        del fixed["nights"]
        with self.assertRaisesRegex(ValueError, "missing_package_price"):
            supply.validate(self.profile, self.policy, self.catalog)

    def test_invalid_stay(self):
        for end in ["2026-12-31", "2026-12-30", "2027-02-29", "2028-01-01"]:
            with self.assertRaises(ValueError):
                self.find(check_out=end)


class SportSupply(TestCase):
    def setUp(self):
        self.profile = profile("sport")
        self.catalog = supply.fixtures("sport")

    def find(self, **patch):
        facts = dict(service="yoga", kind="class", participants=2)
        return supply.lookup(self.profile, self.catalog, facts | patch)

    def test_exact_session_and_participant_limit(self):
        supply.validate(self.profile, None, self.catalog)
        self.assertEqual(self.find(session_id="slot-1")["yoga-class"]["total"], "1000.00")
        self.assertEqual(self.find(session_id="slot-1", participants=5), {})
        self.assertEqual(self.find(session_id="slot-1", service="swimming"), {})
        self.assertEqual(self.find(session_id="slot-2"), {})
        self.assertEqual(self.find(), {})

    def test_membership_does_not_substitute_for_session(self):
        self.assertEqual(self.find(kind="membership")["yoga-membership"]["total"], "6000.00")
        self.assertEqual(self.find(kind="membership", session_id="slot-1"), {})
        self.assertEqual(self.find(kind="membership", participants=True), {})

    def test_wrong_profile_and_unsupported_policy(self):
        with self.assertRaises(ValueError):
            supply.validate(self.profile, {}, self.catalog)
        with self.assertRaises(ValueError):
            supply.validate(self.profile, None, supply.fixtures("hotel"))
        self.catalog["yoga-class"]["service"] = "other"
        with self.assertRaises(ValueError):
            supply.validate(self.profile, None, self.catalog)
        with self.assertRaises(ValueError):
            supply.fixtures("unknown")
