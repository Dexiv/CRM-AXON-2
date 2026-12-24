import json
import unittest

from stand import REPO
from case_form import form_of
from general import FLOW

HOTEL = json.loads((REPO / "architecture/profiles/hotel.json").read_text(encoding="utf-8"))


class Form(unittest.TestCase):
    def test_v2_private_keys_come_from_the_profile(self):
        form = form_of({"profile": {"id": "flow_x", "schema_version": 2, **FLOW}})
        self.assertEqual((form["schema"], form["private"]), (2, ["phone"]))
        self.assertIn({"id": "subject", "title": "Тема обращения", "type": "text"}, form["fields"])

    def test_v1_contact_and_own_fields_are_private(self):
        profile = {**HOTEL, "fields": HOTEL["fields"] + [{"id": "custom_wish", "title": "Пожелания", "type": "text"}]}
        form = form_of({"profile": profile})
        self.assertEqual(form["schema"], 1)
        self.assertEqual(form["private"], ["contact", "custom_wish"])

    def test_only_definitions_never_values(self):
        form = form_of({"profile": {"id": "flow_x", "schema_version": 2, **FLOW}})
        self.assertTrue(all(set(f) == {"id", "title", "type"} for f in form["fields"]))


if __name__ == "__main__":
    unittest.main()
