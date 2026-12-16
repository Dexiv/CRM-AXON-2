"""Exercise the sales extension without views, models, database or network."""
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from axon.core.common import Conflict
from axon.extensions import sales


TODAY = "2026-12-13"
STAY = dict(check_in="2026-12-31", check_out="2027-01-02", adults=2,
            children_ages="none", rooms=1)


class SalesExtension(TestCase):
    def setUp(self):
        self.enterContext(patch.object(sales, "settings", SimpleNamespace(AXON_FIXTURES=True)))
        self.config = sales.template("hotel", "demo")
        self.profile = SimpleNamespace(code="demo", tenant_id="tenant", draft=self.config,
                                       draft_revision=3)

    def test_both_services_share_offer_contract(self):
        sport = dict(service="yoga", kind="class", participants=2, session_id="slot-1")
        for name, service, facts, rate, unit in [
            ("hotel", "exely", STAY, "ny-package", "package"),
            ("hotel", "exely", STAY | {"check_in": "2027-01-08", "check_out": "2027-01-10"},
             "rate-a", "night"),
            ("sport", "sport", sport, "yoga-class", "participant"),
        ]:
            with self.subTest(rate=rate):
                config = sales.template(name, "demo")
                sales.validate("demo", config)
                self.assertEqual(sales.service_id(config), service)
                self.assertEqual(sales.quote_stage(config["profile"], facts), "offered")
                rates, reason = sales.options(config, facts, [], TODAY)
                self.assertEqual(reason, "ok")
                self.assertEqual(set(rates), {rate})
                basis = sales.basis(config, rate, facts | {"contact": "private"})
                self.assertNotIn("contact", basis)
                self.assertEqual(basis["unit"], unit)
                self.assertEqual(Decimal(basis["amount"]) * basis["quantity"],
                                 Decimal(rates[rate]["total"]))

    def test_fixtures_are_opt_in(self):
        sales.settings.AXON_FIXTURES = False
        self.assertEqual(sales.options(self.config, STAY, [], TODAY), ({}, "source_unavailable"))

    def test_grant_is_bound_to_property_and_event(self):
        active = SimpleNamespace(profile_id="first", config=self.config)
        key = "retreat-2027"
        scope = sales.grant_scopes(active)[key]
        customer = SimpleNamespace(entitlements=[{"key": key, "scope": scope}])
        self.assertEqual(sales.confirmed(active, customer), [key])
        other = SimpleNamespace(profile_id="second", config=self.config)
        self.assertEqual(sales.confirmed(other, customer), [])
        self.config["policy"]["campaigns"][1]["id"] = "another_event"
        self.assertEqual(sales.confirmed(active, customer), [])

    def test_duplicate_grant_rejected(self):
        self.config["policy"]["campaigns"][0]["entitlement"] = "retreat-2027"
        with self.assertRaisesRegex(ValueError, "duplicate_campaign_grant"):
            sales.validate("demo", self.config)

    def test_preview_collects_required_fields_before_search(self):
        request = {"action": "preview", "as_of": "2026-12-14", "grants": [],
                   "steps": [{"adults": 2}, STAY]}
        result = sales.preview(self.profile, request, TODAY)
        self.assertEqual(result["as_of"], "2026-12-14")
        self.assertIn("rooms", result["steps"][0]["missing"])
        self.assertEqual(set(result["steps"][1]["rates"]), {"ny-package"})
        with self.assertRaises(ValueError):
            sales.simulation_day({"as_of": "2026-12-12"}, TODAY)

    def test_proposal_is_isolated_and_revision_checked(self):
        original = deepcopy(self.config)
        rule = self.config["policy"]["campaigns"][1] | {"mode": "exclusive"}
        request = {"action": "propose", "revision": 3, "rule": rule, "as_of": "2027-01-31"}
        result = sales.propose(self.profile, request, TODAY)
        self.assertEqual(self.config, original)
        self.assertEqual(result["scope"], "policy_only")
        self.assertIn("eligibility_changed", result["warnings"])
        check = next(row for row in result["checks"]
                     if row["check_in"] == result["as_of"] and row["grant"] is None)
        self.assertIn("rate-a", check["before"]["rates"])
        self.assertFalse(check["after"]["rates"])
        with self.assertRaises(Conflict):
            sales.propose(self.profile, request | {"revision": 2}, TODAY)
