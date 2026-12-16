"""Standalone: python -B -m unittest discover -s architecture/profiles"""
import unittest
from pathlib import Path

if __package__:
    from .validator import allowed, load_profile, parse_profile, validate
else:
    from validator import allowed, load_profile, parse_profile, validate


class Profiles(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parent
        self.hotel = load_profile(root / "hotel.json")
        self.sport = load_profile(root / "sport.json")
        self.guest = dict(check_in="2027-01-10", check_out="2027-01-12",
                          adults=2, rooms=1, children_ages="none")
        self.client = dict(service="yoga", kind="class", participants=1)

    def test_rename_keeps_semantics(self):
        self.hotel["stages"][0]["title"] = "Подбор"
        self.assertEqual(allowed(self.hotel, "intake", self.guest),
                         {"search", "quote", "handoff"})
        self.assertEqual(allowed(self.hotel, "offered", self.guest), {"handoff"})
        self.guest["contact"] = "tester@example.invalid"
        self.assertIn("request", allowed(self.hotel, "offered", self.guest))
        self.assertEqual(allowed(self.hotel, "requested", self.guest), {"status", "handoff"})

    def test_invalid_facts(self):
        for patch in ({"adults": True}, {"adults": 13}, {"rooms": 0},
                      {"children_ages": "18"}, {"children_ages": ""},
                      {"check_in": "2027-02-30"}, {"check_out": "2027-01-10"}):
            with self.subTest(patch=patch):
                self.assertEqual(allowed(self.hotel, "intake", self.guest | patch), {"handoff"})
        self.guest.pop("children_ages")
        self.assertEqual(allowed(self.hotel, "intake", self.guest), {"handoff"})

    def test_hotel_total_is_optional_and_adapter_specific(self):
        spec = next(f for f in self.hotel["fields"] if f["id"] == "guest_count")
        self.hotel["fields"].remove(spec)
        validate(self.hotel)
        self.assertIn("quote", allowed(self.hotel, "intake", self.guest))
        with self.assertRaises(ValueError):
            allowed(self.hotel, "intake", self.guest | {"guest_count": 2})
        self.sport["fields"].append(spec)
        with self.assertRaises(ValueError):
            validate(self.sport)

    def test_hotel_composition_gates_search_quote_and_submission(self):
        facts = self.guest | {"children_ages": "0,7,7,17", "contact": "lab"}
        for count in (True, 0, 2, 5, 7, 21):
            for stage in ("intake", "offered"):
                self.assertEqual(allowed(self.hotel, stage, facts | {"guest_count": count}), {"handoff"})
        self.assertIn("quote", allowed(self.hotel, "intake", facts | {"guest_count": 6}))
        self.assertIn("request", allowed(self.hotel, "offered", facts | {"guest_count": 6}))

    def test_sport_slots(self):
        self.assertEqual(allowed(self.sport, "intake", self.client), {"search", "handoff"})
        args = self.client | {"session_id": "yoga-10-17"}
        self.assertIn("quote", allowed(self.sport, "intake", args))
        self.assertNotIn("quote", allowed(self.sport, "intake", args | {"kind": "membership"}))
        self.assertIn("quote", allowed(self.sport, "intake", self.client | {"kind": "membership"}))

    def test_unknown_secret_or_code(self):
        for patch in ({"token": "test"}, {"chat": []}, {"script": "x"}, {"adapter": "custom"},
                      {"schema_version": True}, {"discounts": "free"}):
            with self.assertRaises(ValueError):
                validate(self.hotel | patch)
        with self.assertRaises(ValueError):
            allowed(self.hotel, "intake", self.guest | {"price": 100})

    def test_import_boundary(self):
        for raw in (b'{"x":1,"x":2}', b'0'*262145, b'\xff', b'['*2500):
            with self.assertRaises(ValueError):
                parse_profile(raw)

    def test_cannot_remove_required(self):
        self.hotel["fields"][0]["required"] = []
        with self.assertRaises(ValueError):
            validate(self.hotel)

    def test_operations_allowlist(self):
        self.sport["stages"][0]["operations"].append("request")
        with self.assertRaises(ValueError):
            validate(self.sport)

    def test_transitions(self):
        edges = self.hotel["transitions"]
        for target in ("intake", "missing", "requested"):
            with self.assertRaises(ValueError):
                validate(self.hotel | {"transitions": [edges[0] | {"to": target}, *edges[1:]]})
        with self.assertRaises(ValueError):
            validate(self.hotel | {"transitions": [*edges, edges[0]]})

    def test_extra_stage(self):
        self.hotel["stages"].append(dict(id="review", title="Проверка", operations=["quote", "handoff"]))
        with self.assertRaises(ValueError):
            validate(self.hotel)
        self.hotel["stages"][0]["operations"].remove("quote")
        self.hotel["transitions"][0]["from"] = "review"
        self.hotel["transitions"].append({"from":"intake", "event":"details_complete", "to":"review"})
        validate(self.hotel)

    def test_field_limit_and_types(self):
        fields = self.hotel["fields"]
        fields.append(dict(id="custom_flag", title="Питание", type="boolean", required=["quote"]))
        fields.append(dict(id="custom_time", title="Время", type="datetime", required=["quote"]))
        for n in range(100-len(fields)):
            fields.append(dict(id=f"custom_{n}", title=f"Поле {n}", type="boolean", required=[]))
        validate(self.hotel)
        facts = self.guest | {"custom_flag": False}
        self.assertNotIn("quote", allowed(self.hotel, "intake", facts))
        facts["custom_time"] = "2027-01-01T10:00:00+06:00"
        self.assertIn("quote", allowed(self.hotel, "intake", facts))
        fields.append(dict(id="custom_end", title="Финал", type="boolean", required=[]))
        with self.assertRaises(ValueError):
            validate(self.hotel)

