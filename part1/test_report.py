import csv
import io
import unittest
from decimal import Decimal

import stand  # noqa: F401  puts the CRM core on the path
from report import HIDDEN, add_total, csv_text, redact, safe_cell


class Cell(unittest.TestCase):
    def test_formula_prefixes_are_neutralized(self):
        for value in ("=1+1", "+7 700", "-5", "@SUM(A1)", "\t=cmd", "\r=cmd"):
            with self.subTest(value=value):
                self.assertEqual(safe_cell(value), "'" + value)

    def test_plain_values_stay(self):
        self.assertEqual(safe_cell("Гость"), "Гость")
        self.assertEqual(safe_cell(None), "")
        self.assertEqual(safe_cell(5), "5")
        self.assertEqual(safe_cell(True), "да")
        self.assertEqual(safe_cell(False), "нет")


class Csv(unittest.TestCase):
    def test_header_only_when_asked_and_cells_are_safe(self):
        text = csv_text(["Клиент", "Срок"], [["=HYPERLINK(1)", None], ["Анна; \"Б\"", "2026"]], header=True)
        rows = list(csv.reader(io.StringIO(text), delimiter=";"))
        self.assertEqual(rows, [["Клиент", "Срок"], ["'=HYPERLINK(1)", ""], ["Анна; \"Б\"", "2026"]])
        self.assertEqual(csv_text(["Клиент"], [["x"]], header=False), "x\r\n")


class Redact(unittest.TestCase):
    def test_hides_secrets_at_any_depth_without_changing_the_input(self):
        payload = {"code": "hotel", "secret": "s", "nested": [{"api_key": "k", "Token": "t", "ok": 1}],
                   "digest": "d", "verify_token": "v", "password": "p", "signature": "x", "access_token": "a"}
        clean = redact(payload)
        self.assertEqual(clean, {"code": "hotel", "secret": HIDDEN, "nested": [{"api_key": HIDDEN, "Token": HIDDEN, "ok": 1}],
                                 "digest": HIDDEN, "verify_token": HIDDEN, "password": HIDDEN, "signature": HIDDEN,
                                 "access_token": HIDDEN})
        self.assertEqual(payload["secret"], "s")

    def test_keeps_ordinary_service_fields(self):
        payload = {"case": "c", "action": "transfer", "owner": "o", "submission_verified": True, "text": "Заметка",
                   "calls": [{"input_tokens": 120, "output_tokens": 30}]}
        self.assertEqual(redact(payload), payload)


class Totals(unittest.TestCase):
    def test_sums_by_currency_without_mutation(self):
        first = add_total({}, "KGS", Decimal("100.50"))
        second = add_total(first, "KGS", Decimal("9.50"))
        third = add_total(second, "USD", Decimal("1"))
        self.assertEqual(first, {"KGS": Decimal("100.50")})
        self.assertEqual(third, {"KGS": Decimal("110.00"), "USD": Decimal("1")})


if __name__ == "__main__":
    unittest.main()
