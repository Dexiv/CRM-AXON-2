import unittest

import stand  # noqa: F401  puts the CRM core on the path
from axon.core import process
from axon.core.instructions import public_field
from general import FLOW, profile_entries

CODE = "flow_" + "0" * 32


def config():
    return {"profile": {"id": CODE, "schema_version": 2, **FLOW}}


class Flow(unittest.TestCase):
    def test_flow_passes_the_v2_validator(self):
        process.validate(CODE, config())

    def test_only_the_phone_is_private_and_every_other_field_is_public(self):
        for spec in FLOW["fields"]:
            with self.subTest(field=spec["id"]):
                self.assertEqual(public_field(spec, set(FLOW["private"])), spec["id"] != "phone")
        self.assertFalse(public_field({"id": "phone", "title": "Телефон", "type": "text"}, set()))

    def test_phone_is_asked_only_after_callback_yes(self):
        profile = config()["profile"]
        state = process.advance(profile, process.start(profile), "fields", {
            "subject": "Семинар", "format": "Онлайн", "participants": 12, "event_date": "2027-02-01", "callback": False})
        self.assertEqual(process.next_step(profile, state), {"allowed": ["update", "handoff", "submit"], "missing": []})
        state = process.advance(profile, state, "fields", {"callback": True})
        self.assertEqual(process.next_step(profile, state)["missing"], ["phone"])
        self.assertNotIn("submit", process.next_step(profile, state)["allowed"])


class Entries(unittest.TestCase):
    def test_adapter_profiles_first_then_v2_profiles(self):
        rows = [(CODE, {"title": "Заявка", "schema_version": 2}), ("sport", {"title": "Спорт", "schema_version": 1}),
                ("hotel", {"title": "Гостиница", "schema_version": 1})]
        self.assertEqual([e["code"] for e in profile_entries(rows)], ["hotel", "sport", CODE])
        self.assertEqual(profile_entries(rows)[2]["schema"], 2)

    def test_other_v1_profiles_are_not_offered(self):
        self.assertEqual(profile_entries([("legacy", {"title": "Старый", "schema_version": 1})]), [])


if __name__ == "__main__":
    unittest.main()
