import unittest

import stand  # noqa: F401  puts the CRM core on the path
from directory import NAME_LIMIT, CONTACT_LIMIT, clean_contact, clean_name, parse_cursor, parse_edit, public_version, version_of


class Fields(unittest.TestCase):
    def test_name_is_trimmed_and_bounded(self):
        self.assertEqual(clean_name("  Айгерим С.  "), "Айгерим С.")
        for bad in ("", "   ", "я" * (NAME_LIMIT + 1), None, 5, "a\nb", "a\x00b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_name(bad)

    def test_contact_may_be_removed_with_null(self):
        self.assertIsNone(clean_contact(None))
        self.assertEqual(clean_contact(" +996 555 010 203 "), "+996 555 010 203")
        for bad in ("", " ", "x" * (CONTACT_LIMIT + 1), 7, {"contact": "a"}, "a\tb"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_contact(bad)


class Version(unittest.TestCase):
    def test_changes_with_name_or_contact(self):
        base = version_of("Иван", {"contact": "a@example.invalid"})
        self.assertEqual(base, version_of("Иван", {"contact": "a@example.invalid"}))
        self.assertNotEqual(base, version_of("Иван", {"contact": "b@example.invalid"}))
        self.assertNotEqual(base, version_of("Иван Петров", {"contact": "a@example.invalid"}))
        self.assertNotEqual(version_of("Иван", {}), version_of("Иван", {"contact": "a@example.invalid"}))


class Restricted(unittest.TestCase):
    def test_a_restricted_entry_carries_nothing_derived_from_the_contact(self):
        # The version is a digest of name and contact: with the name shown, it would let the contact be guessed.
        self.assertIsNone(public_version("Иван", {"contact": "+77010000000"}, editable=False))
        self.assertEqual(public_version("Иван", {"contact": "+77010000000"}, editable=True),
                         version_of("Иван", {"contact": "+77010000000"}))


class Cursor(unittest.TestCase):
    def test_parses_name_and_id(self):
        self.assertEqual(parse_cursor("Анна|00000000-0000-0000-0000-000000000001")[0], "Анна")

    def test_refuses_nul_and_broken_cursors(self):
        for bad in ("\x00|00000000-0000-0000-0000-000000000001", "Анна|x", "x" * 300 + "|00000000-0000-0000-0000-000000000001"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_cursor(bad)


class Edit(unittest.TestCase):
    def test_parses_a_complete_edit(self):
        self.assertEqual(parse_edit({"name": " Иван ", "contact": None, "expected": "ab" * 8}), ("Иван", None, "ab" * 8))

    def test_every_key_is_required_and_no_other(self):
        for bad in ({"name": "Иван", "contact": None}, {"name": "Иван", "contact": None, "expected": "x", "extra": 1},
                    {"name": "Иван", "contact": None, "expected": 5}, {"name": "Иван", "contact": None, "expected": ""}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_edit(bad)


if __name__ == "__main__":
    unittest.main()
