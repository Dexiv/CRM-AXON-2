import unittest

import stand  # noqa: F401  puts the CRM core on the path
from ops import APPEND_ONLY, EXEMPT, SCOPED, uncovered


class Coverage(unittest.TestCase):
    """Every table with a tenant column is either checked by the RLS report or exempt with a reason."""

    def test_names_a_tenant_table_the_report_does_not_check(self):
        self.assertEqual(uncovered(["case", "aftercare", "membership"], scoped=("case",), exempt={"membership": "x"}),
                         ["aftercare"])

    def test_nothing_uncovered_when_every_table_is_listed(self):
        self.assertEqual(uncovered(["case", "membership"], scoped=("case",), exempt={"membership": "x"}), [])

    def test_the_tables_of_axon_077_are_checked(self):
        # Migrations 0017 and 0018: RLS with tenant_scope and the axon_protected trigger (no update or delete).
        for table in ("aftercare", "requestreading"):
            with self.subTest(table=table):
                self.assertIn(table, SCOPED)
                self.assertIn(table, APPEND_ONLY)

    def test_every_exemption_has_a_reason(self):
        self.assertTrue(all(reason.strip() for reason in EXEMPT.values()))
        self.assertFalse(set(EXEMPT) & set(SCOPED))


if __name__ == "__main__":
    unittest.main()
