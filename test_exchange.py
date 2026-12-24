import json
import unittest
from copy import deepcopy

from stand import HERE, REPO
from axon import supply
from exchange import FORMAT, apply_import, export_snapshot, parse_import

GRAPH = json.loads((HERE / "pipeline.json").read_text(encoding="utf-8-sig"))
PROFILE = json.loads((REPO / "architecture/profiles/hotel.json").read_text(encoding="utf-8"))
CONFIG = {"profile": PROFILE, "policy": None, "catalog": supply.fixtures("hotel"), "pipeline": GRAPH, "assistant": {"x": 1}}


class Exchange(unittest.TestCase):
    def test_export_carries_only_the_editable_parts(self):
        snap = export_snapshot("hotel", 3, CONFIG)
        self.assertEqual(snap["format"], FORMAT)
        self.assertEqual(set(snap["editable"]), {"pipeline", "catalog", "fields"})
        self.assertNotIn("assistant", json.dumps(snap))
        self.assertEqual(snap["source_version"], 3)

    def test_round_trip_reproduces_the_editable_parts(self):
        snap = json.loads(json.dumps(export_snapshot("hotel", 3, CONFIG)))
        draft = deepcopy(CONFIG)
        draft["pipeline"] = {"initial": "x", "stages": [], "transitions": []}
        candidate = apply_import(draft, parse_import(snap, "hotel"))
        self.assertEqual(candidate["pipeline"], GRAPH)
        self.assertEqual(candidate["assistant"], {"x": 1})
        self.assertEqual(candidate["profile"]["currency"], PROFILE["currency"])

    def test_refuses_a_file_with_a_foreign_tenant_or_any_extra_key(self):
        snap = export_snapshot("hotel", 3, CONFIG)
        for tampered in ({**snap, "tenant_id": "x"}, {**snap, "editable": {**snap["editable"], "policy": {}}},
                         {**snap, "editable": {**snap["editable"], "profile": {"adapter": "sport"}}}):
            with self.subTest(keys=sorted(tampered)), self.assertRaises(ValueError):
                parse_import(tampered, "hotel")

    def test_refuses_another_profile_and_another_format(self):
        snap = export_snapshot("hotel", 3, CONFIG)
        with self.assertRaisesRegex(ValueError, "exchange.code"):
            parse_import(snap, "sport")
        with self.assertRaisesRegex(ValueError, "exchange.format"):
            parse_import({**snap, "format": "other"}, "hotel")

    def test_refuses_a_non_object(self):
        with self.assertRaises(ValueError):
            parse_import(["pipeline"], "hotel")


if __name__ == "__main__":
    unittest.main()


class StrictTypes(unittest.TestCase):
    def test_refuses_non_integer_versions(self):
        snap = export_snapshot("hotel", 3, CONFIG)
        for bad in ({**snap, "version": True}, {**snap, "version": 1.0}, {**snap, "source_version": {"x": 1}},
                    {**snap, "source_version": "3"}, {**snap, "source_version": True}):
            with self.subTest(bad={k: bad[k] for k in ("version", "source_version")}), self.assertRaises(ValueError):
                parse_import(bad, "hotel")
