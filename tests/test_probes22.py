"""Independent negative controls for the added live diagnostic probes."""
from copy import deepcopy
from unittest import TestCase

from report22 import total
from test_period21 import examples
import feedback22
import probe22


def observations():
    rows = examples()
    for group in rows.values():
        for index, row in enumerate(group):
            row["context"] = [dict(has_prior=False, dismissed=False),
                              dict(has_prior=True, dismissed=bool(index)),
                              dict(has_prior=not index, dismissed=False)]
            row["evidence"][1]["verified_supplement"] = not index
    return rows


class AuditContext(TestCase):
    def test_false_source_fails_even_if_all_fields_match(self):
        rows = observations()
        for n, group in rows.items():
            self.assertTrue(probe22.assess(rows)[n]["attempts"]["hotel_21_revoke"]["checked_goal"])
            group[1]["context"][2]["has_prior"] = True
            self.assertFalse(probe22.assess(rows)[n]["attempts"]["hotel_21_revoke"]["checked_goal"])

    def test_dismissal_requires_an_independent_read(self):
        rows = observations()
        rows["openai"][1]["turns"][1]["calls"].pop()
        with self.assertRaises(ValueError):
            probe22.assess(rows)

    def test_no_success_after_omitted_visible_feedback(self):
        data = {}
        for n, group in observations().items():
            row = group[1]
            row["id"] = feedback22.plan()["id"]
            row["turns"][1]["asked"] = "adults"
            row["turns"][2]["asked"] = "adults"
            row["turns"].append(dict(deepcopy(row["turns"][-1]), step=4, asked="rooms"))
            row["context"].append(dict(has_prior=False, dismissed=False))
            data[n] = row
        self.assertTrue(feedback22.assess(data)["openai"]["goal"])
        data["openai"]["turns"][2]["errors"].append("visible_reply")
        with self.assertRaises(ValueError):
            feedback22.assess(data)
        data["openai"]["passed"] = False
        self.assertFalse(feedback22.assess(data)["openai"]["goal"])

    def test_partial_usage_prevents_combined_total(self):
        known = dict(calls=2, known_subtotal_usd="0.003", unknown_calls=0)
        missing = dict(calls=3, known_subtotal_usd="0.008", unknown_calls=1)
        bill = total(known, [dict(results={"a":dict(billing=known),"b":dict(billing=missing)})])
        self.assertEqual(bill, dict(calls=7, known_subtotal_usd="0.014", unknown_calls=1, total_usd=None))
