"""The read-only import contract on synthetic data, without a database or network."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "axon.settings")
import django
django.setup()
from django.test import override_settings
from axon import pms_snapshot as feed


class SnapshotTests(unittest.TestCase):
    tenant = SimpleNamespace(pk=UUID("33333333-3333-4333-8333-333333333333"), enabled=True)
    now = datetime(2027, 2, 1, 12, tzinfo=timezone.utc)
    start, end = date(2027, 2, 5), date(2027, 2, 9)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(LOCAL=False, AXON_INVENTORY_SNAPSHOT_DIR=str(self.root)))
        self.file = self.root / (str(self.tenant.pk) + ".json")
        self.sample = {"version": 1, "tenant_id": str(self.tenant.pk), "as_of": self.now.isoformat(),
            "complete": True, "horizon": {"start": "2027-02-01", "end": "2027-03-01"},
            "catalog": [{"code": "comfort", "capacity": 2}],
            "units": [{"code": "ROOM_A", "category": "comfort", "capacity": 2, "in_service": True,
                       "busy": [["2027-02-01", "2027-02-05"]]}]}
        self.save()

    def save(self, payload=None):
        self.file.write_text(json.dumps(self.sample if payload is None else payload), encoding="utf-8")

    def lookup(self, **kwargs):
        args = dict(tenant=self.tenant, start=self.start, end=self.end, guests=2, category="comfort", now=self.now)
        return feed.lookup_if_configured(**{**args, **kwargs})

    def test_departure_is_exclusive_and_ids_never_leave_source(self):
        r = self.lookup()
        self.assertEqual(r["status"], "available")
        self.assertEqual(r["source"], "pms_snapshot")
        self.assertEqual(r["data_as_of"], self.now.isoformat())
        self.assertEqual(r["categories"][0]["available_units"], 1)
        self.assertNotIn("ROOM_A", json.dumps(r))
        self.assertEqual(self.lookup(start=self.start-timedelta(days=1))["status"], "unavailable")

    def test_freshness_bounds_and_clock(self):
        for age, status in [(300, "available"), (301, "unknown"), (-30, "available"), (-31, "unknown")]:
            with self.subTest(age=age):
                self.save({**self.sample, "as_of": (self.now-timedelta(seconds=age)).isoformat()})
                self.assertEqual(self.lookup()["status"], status)
        self.save({**self.sample, "as_of": "2027-02-01T12:00:00"})
        self.assertEqual(self.lookup()["reason"], "source_invalid")

    def test_missing_or_wrong_scope_returns_unknown_not_sold_out(self):
        self.assertEqual(self.lookup(category="family")["reason"], "no_coverage")
        self.assertEqual(self.lookup(end=date(2027,3,2))["reason"], "outside_horizon")
        self.save({**self.sample, "tenant_id": "44444444-4444-4444-8444-444444444444"})
        self.assertEqual(self.lookup()["status"], "unknown")
        self.file.unlink()
        self.assertEqual(self.lookup()["source"], "none")

    def test_incomplete_or_corrupt_file_does_not_reuse_previous_result(self):
        self.assertEqual(self.lookup()["status"], "available")
        for key, val in [("complete", False), ("complete", 1), ("version", True), ("catalog", []), ("units", {})]:
            with self.subTest(key=key):
                self.save({**self.sample, key: val})
                self.assertEqual(self.lookup()["reason"], "source_invalid")
        self.file.write_bytes(b"{")
        self.assertEqual(self.lookup()["status"], "unknown")
        self.file.write_text('{"version":1,"version":2}', encoding="utf-8")
        self.assertEqual(self.lookup()["status"], "unknown")

    def test_size_types_and_allowlisted_schema(self):
        for change in (
            lambda d: d.update(extra="unsupported"),
            lambda d: d["units"][0].update(capacity=True),
            lambda d: d["units"][0].update(busy=[["2027-02-08", "2027-02-07"]]),
            lambda d: d["units"].append(dict(d["units"][0])),
        ):
            item = deepcopy(self.sample); change(item); self.save(item)
            self.assertEqual(self.lookup()["status"], "unknown")
        self.file.write_bytes(b"x" * (feed.MAX_BYTES+1))
        self.assertEqual(self.lookup()["reason"], "source_invalid")

    def test_physical_continuity_capacity_and_out_of_service(self):
        unit = self.sample["units"][0]
        self.sample["units"] = [
            {**unit, "code": "A", "busy": [["2027-02-05", "2027-02-07"]]},
            {**unit, "code": "B", "busy": [["2027-02-07", "2027-02-09"]]},
            {**unit, "code": "C", "in_service": False}, {**unit, "code": "D", "capacity": 1}]
        self.save()
        self.assertEqual(self.lookup()["status"], "unavailable")
        self.assertEqual(self.lookup(guests=1)["status"], "available")
        self.assertEqual(self.lookup(guests=3)["reason"], "capacity")
        self.sample["units"] = []; self.save()
        self.assertEqual(self.lookup()["status"], "unavailable")

    def test_provider_cannot_be_implicitly_enabled(self):
        with override_settings(LOCAL=True):
            self.assertIsNone(self.lookup())
        with override_settings(AXON_INVENTORY_SNAPSHOT_DIR=""):
            self.assertIsNone(self.lookup())
        with override_settings(AXON_INVENTORY_SNAPSHOT_DIR="relative"):
            self.assertEqual(self.lookup()["status"], "unknown")
        self.assertIsNone(self.lookup(tenant=SimpleNamespace(pk=self.tenant.pk, enabled=False)))


if __name__ == "__main__":
    unittest.main()
