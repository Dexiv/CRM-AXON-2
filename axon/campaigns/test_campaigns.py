import json
from itertools import combinations
from pathlib import Path
from unittest import TestCase

from axon.campaigns import decide, validate


class CampaignRules(TestCase):
    def setUp(self):
        self.config = json.loads(Path(__file__).with_name("sample.json").read_text("utf8"))
        self.package, self.retreat = self.config["campaigns"]
        self.all_rates = ["unlisted", "retreat-pass", "rate-a", "ny-package", "rate-a"]
        self.verified = frozenset({"retreat-2027"})

    def search(self, start="2026-12-31", end="2027-01-04", **kwargs):
        options = {"rate_ids": self.all_rates, "as_of": "2026-12-13"}
        return decide(self.config, check_in=start, check_out=end, **(options | kwargs))

    def test_only_the_package_even_if_regular_present(self):
        self.assertEqual(self.search().rates, ("ny-package",))
        self.assertEqual(self.search().campaigns, ("new_year",))
        self.assertEqual(self.search().reason, "ok")
        self.assertEqual(self.search(rate_ids=["rate-a"]).reason, "no_matching_rate")
        self.assertEqual(self.search(rate_ids=[]).rates, ())

    def test_overlapping_night_blocks_all_regular_options(self):
        for start, end in [("2026-12-30", "2027-01-01"), ("2027-01-02", "2027-01-04"),
                           ("2026-12-31", "2027-01-03"), ("2026-12-30", "2027-01-05")]:
            with self.subTest(start=start, end=end):
                self.assertEqual(self.search(start, end).reason, "package_dates")
                self.assertEqual(self.search(start, end).rates, ())

    def test_checkout_is_exclusive_and_private_rates_never_default(self):
        for start, end in [("2026-12-30", "2026-12-31"), ("2027-01-04", "2027-01-05")]:
            self.assertEqual(self.search(start, end, entitlements=self.verified).rates, ("rate-a",))

    def test_expired_or_not_yet_on_sale_does_not_reopen_regular(self):
        self.assertEqual(self.search(as_of="2026-10-31").reason, "sales_closed")
        self.assertEqual(self.search(as_of="2026-11-01").rates, ("ny-package",))
        self.package["sales_until"] = "2026-12-15"
        self.assertEqual(self.search(as_of="2026-12-15").reason, "sales_closed")

    def test_parallel_is_additive_and_requires_exact_verified_entitlement(self):
        stay = ("2027-01-30", "2027-02-02")
        self.assertEqual(self.search(*stay).rates, ("rate-a",))
        self.assertEqual(self.search(*stay, entitlements=frozenset({"another-event"})).rates, ("rate-a",))
        self.assertEqual(self.search(*stay, entitlements=self.verified).rates, ("retreat-pass", "rate-a"))
        self.assertEqual(self.search(*stay, rate_ids=["retreat-pass"]).reason, "eligibility_required")
        self.assertEqual(self.search(*stay, rate_ids=["rate-a"], entitlements=self.verified).rates,
                         ("rate-a",))
        self.assertEqual(self.search("2027-01-31", "2027-02-01", entitlements=self.verified).rates,
                         ("retreat-pass", "rate-a"))
        with self.assertRaises(ValueError):
            self.search(*stay, entitlements="retreat-2027")

    def test_parallel_special_rate_never_leaks_to_adjacent_nights(self):
        self.assertEqual(self.search("2027-01-29", "2027-01-31",
                                     entitlements=self.verified).rates, ("rate-a",))
        self.retreat["sales_until"] = "2027-01-15"
        self.assertEqual(self.search("2027-01-30", "2027-01-31", as_of="2027-01-15",
                                     entitlements=self.verified).rates, ("rate-a",))

    def test_cancelled_package_releases_nights_but_not_special_rate(self):
        self.package["enabled"] = False
        self.assertEqual(self.search().rates, ("rate-a",))
        self.assertEqual(self.search(rate_ids=["ny-package"]).rates, ())
        self.config["regular_rates"].append("ny-package")
        with self.assertRaisesRegex(ValueError, "rate_reused"):
            validate(self.config)

    def test_fixed_dates_require_full_package(self):
        self.package.update(stay="exact")
        del self.package["nights"]
        self.assertEqual(self.search().rates, ("ny-package",))
        self.assertEqual(self.search(end="2027-01-01").reason, "package_dates")
        self.assertEqual(self.search(start="2027-01-01").reason, "package_dates")

    def test_multiple_package_lengths_on_one_arrival(self):
        for day in (1, 2, 4):
            self.assertEqual(self.search(end=f"2027-01-0{day}").rates, ("ny-package",))
        self.assertEqual(self.search(end="2027-01-03").reason, "package_dates")
        self.assertEqual(self.search("2027-01-01", "2027-01-02").reason, "package_dates")
        for invalid in ([0], [1, 5], [1, 1], [True], []):
            self.package["nights"] = invalid
            with self.assertRaises(ValueError):
                validate(self.config)

    def test_conflict_at_publication_and_spanning_adjacent_packages(self):
        self.retreat["from"] = "2027-01-02"
        with self.assertRaisesRegex(ValueError, "conflict"):
            validate(self.config)
        self.retreat.update(mode="exclusive", **{"from": "2027-01-04"})
        validate(self.config)
        self.assertEqual(self.search(end="2027-01-05").reason, "campaign_conflict")

    def test_parallel_overlap_does_not_expand_permissions(self):
        self.config["campaigns"].append(self.retreat | {
            "id": "conference", "rates": ["conference-special"], "entitlement": "conference-badge"
        })
        self.all_rates.append("conference-special")
        got = self.search("2027-01-30", "2027-02-01", entitlements=self.verified)
        self.assertEqual(got.rates, ("retreat-pass", "rate-a"))
        self.assertEqual(got.campaigns, ("conference", "retreat"))

    def test_every_subset_of_provider_inventory_is_intersected_with_allowed_rates(self):
        inventory = ("retreat-pass", "unlisted", "rate-a", "ny-package")
        cases = [
            ("2026-12-29", "2026-12-31", self.verified, {"rate-a"}),
            ("2026-12-30", "2027-01-01", self.verified, set()),
            ("2026-12-31", "2027-01-02", self.verified, {"ny-package"}),
            ("2027-01-30", "2027-02-02", frozenset(), {"rate-a"}),
            ("2027-01-30", "2027-02-02", self.verified, {"retreat-pass", "rate-a"}),
        ]
        for start, end, rights, allowed in cases:
            for count in range(len(inventory) + 1):
                for supplied in combinations(inventory, count):
                    with self.subTest(start=start, supplied=supplied, rights=rights):
                        result = self.search(start, end, rate_ids=supplied, entitlements=rights)
                        expected = tuple(rate for rate in supplied if rate in allowed)
                        self.assertEqual(result.rates, expected)
                        self.assertEqual(result.reason == "ok", bool(expected))

    def test_no_unknown_keys_coercion_or_scripts(self):
        base = self.package.copy()
        for patch in [{"id": "retreat"}, {"python": "ignored"}, {"enabled": 1}, {"mode": "maybe"},
                      {"from": "2026-12-32"}, {"until": "2026-12-31"}, {"rates": ["rate-a"]},
                      {"sales_from": "2027-01-02"}, {"entitlement": False}, {"rates": []}]:
            with self.subTest(patch=patch):
                self.config["campaigns"][0] = base | patch
                with self.assertRaises(ValueError):
                    validate(self.config)

    def test_invalid_search_arguments(self):
        for opts in ({"as_of": "2027-01-01"}, {"start": "31.12.2026"}, {"end": "2026-12-31"},
                     {"rate_ids": "ny-package"}, {"rate_ids": [None]}, {"as_of": "2026-W01-2"}):
            with self.assertRaises(ValueError):
                self.search(**opts)
