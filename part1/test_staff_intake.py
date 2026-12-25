import unittest
from uuid import uuid4

import stand  # noqa: F401  puts the CRM core on the path
from staff_intake import REVISIONS, changed_keys, clean_facts, fields_of, fold, parse_amend, parse_create, parse_submit, revision_allowed

FIELDS = [{"id": "adults", "type": "number", "min": 1, "max": 10}, {"id": "breakfast", "type": "boolean"},
          {"id": "category", "type": "choice", "values": ["standard", "suite"]}, {"id": "check_in", "type": "date"},
          {"id": "arrival", "type": "datetime"}, {"id": "wish", "type": "text", "max_length": 20}]


class Facts(unittest.TestCase):
    def test_each_field_by_its_type(self):
        facts = {"adults": 2, "breakfast": True, "category": "suite", "check_in": "2027-02-01",
                 "arrival": "2027-02-01T14:00:00+06:00", "wish": " у окна "}
        self.assertEqual(clean_facts(FIELDS, facts), {**facts, "wish": "у окна"})

    def test_absent_fields_stay_absent(self):
        self.assertEqual(clean_facts(FIELDS, {}), {})

    def test_refuses_values_outside_the_definition(self):
        for bad in ({"adults": 0}, {"adults": 11}, {"adults": True}, {"adults": "2"}, {"breakfast": 1},
                    {"category": "villa"}, {"check_in": "2027-02-30"}, {"check_in": "01.02.2027"},
                    {"arrival": "завтра"}, {"arrival": "2027-02-01T14:00:00"}, {"wish": "x" * 21},
                    {"wish": "a\x00b"}, {"unknown": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_facts(FIELDS, bad)


def create(**over):
    return {"profile": "hotel", "customer": {"name": "Айгерим"}, "source": "phone", "facts": {},
            "event_id": str(uuid4()), **over}


class Create(unittest.TestCase):
    def test_new_and_existing_customer(self):
        self.assertEqual(parse_create(create())["customer"], {"name": "Айгерим"})
        known = str(uuid4())
        self.assertEqual(parse_create(create(customer={"id": known}))["customer"], {"id": known})

    def test_refuses_malformed_requests(self):
        for bad in (create(source="email"), create(source=["phone"]), create(source={"a": 1}),
                    create(customer={"id": "x"}), create(customer={"id": str(uuid4()), "name": "a"}),
                    create(customer={"name": " "}), create(event_id="1"), create(allow_duplicate="yes"),
                    create(comment="x" * 501), create(extra=1), create(profile="Hotel")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_create(bad)

    def test_amend_needs_a_reason_and_submit_a_version(self):
        event = str(uuid4())
        self.assertEqual(parse_amend({"action": "amend", "expected": 1, "facts": {}, "comment": "", "reason": " звонок ",
                                      "event_id": event})["reason"], "звонок")
        for bad in ({"action": "amend", "expected": 1, "facts": {}, "comment": "", "reason": " ", "event_id": event},
                    {"action": "amend", "expected": 0, "facts": {}, "comment": "", "reason": "a", "event_id": event},
                    {"action": "amend", "expected": True, "facts": {}, "comment": "", "reason": "a", "event_id": event}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_amend(bad)
        with self.assertRaises(ValueError):
            parse_submit({"action": "submit", "expected": "1", "event_id": event})


class Definitions(unittest.TestCase):
    def test_fields_come_from_the_given_version_with_their_bounds(self):
        config = {"profile": {"fields": [{"id": "adults", "title": "Взрослых", "type": "number", "min": 1, "max": 12,
                                          "required": ["quote"]}, {"id": "contact", "type": "text", "max_length": 100}]}}
        fields = fields_of(config, private={"contact"})
        self.assertEqual(fields, [{"id": "adults", "title": "Взрослых", "type": "number", "private": False, "min": 1, "max": 12},
                                  {"id": "contact", "title": "contact", "type": "text", "private": True, "max_length": 100}])


class Cap(unittest.TestCase):
    def test_a_case_has_a_bounded_number_of_staff_revisions(self):
        from axon.core.common import Conflict
        revision_allowed(REVISIONS - 1)
        with self.assertRaises(Conflict) as caught:
            revision_allowed(REVISIONS)
        self.assertEqual(str(caught.exception), "intake_limit")


class Journal(unittest.TestCase):
    created = {"kind": "created", "revision": 1, "facts": {"adults": 2}, "comment": ""}

    def test_creation_is_the_first_submission(self):
        state = fold([self.created])
        self.assertEqual((state["revision"], state["submitted_revision"], state["needs_resubmission"]), (1, 1, False))

    def test_a_significant_change_needs_a_new_submission_and_keeps_the_submitted_snapshot(self):
        amended = {"kind": "amended", "revision": 2, "facts": {"adults": 3}, "comment": "", "reason": "звонок",
                   "changed": ["adults"]}
        state = fold([self.created, amended])
        self.assertTrue(state["needs_resubmission"])
        self.assertEqual(state["submitted_facts"], {"adults": 2})
        state = fold([self.created, amended, {"kind": "submitted", "revision": 2}])
        self.assertEqual((state["submitted_revision"], state["submitted_facts"], state["needs_resubmission"]),
                         (2, {"adults": 3}, False))

    def test_a_comment_alone_is_not_significant(self):
        amended = {"kind": "amended", "revision": 2, "facts": {"adults": 2}, "comment": "перезвонить", "reason": "a",
                   "changed": []}
        self.assertFalse(fold([self.created, amended])["needs_resubmission"])

    def test_refuses_a_broken_journal(self):
        for bad in ([], [{**self.created, "revision": 2}], [self.created, {**self.created}],
                    [self.created, {"kind": "submitted", "revision": 2}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fold(bad)

    def test_changed_keys_include_removed_fields(self):
        self.assertEqual(changed_keys({"a": 1, "b": 2}, {"a": 1, "c": 3}), ["b", "c"])


if __name__ == "__main__":
    unittest.main()
