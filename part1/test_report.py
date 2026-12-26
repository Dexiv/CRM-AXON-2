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

    def test_hidden_formula_prefixes_are_neutralized(self):
        # Spreadsheets skip leading spaces and line breaks, and some read full-width signs as formulas.
        for value in (" =1+1", "\n=cmd", "  @SUM(A1)", "＝1+1", "＋7", "－5", "＠A1", "\u00a0=cmd", "\u2003+1"):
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
        self.assertEqual(csv_text(["Клиент"], [["x"]], header=False), '"x"\r\n')

    def test_every_cell_is_quoted_so_a_comma_import_cannot_split_it(self):
        self.assertEqual(csv_text(["Клиент"], [["a,=1+1"]], header=False), '"a,=1+1"\r\n')


class Redact(unittest.TestCase):
    def test_hides_secrets_at_any_depth_without_changing_the_input(self):
        payload = {"code": "hotel", "secret": "s", "nested": [{"api_key": "k", "Token": "t", "ok": 1}],
                   "digest": "d", "verify_token": "v", "password": "p", "signature": "x", "access_token": "a"}
        clean = redact(payload)
        self.assertEqual(clean, {"code": "hotel", "secret": HIDDEN, "nested": [{"api_key": HIDDEN, "Token": HIDDEN, "ok": 1}],
                                 "digest": HIDDEN, "verify_token": HIDDEN, "password": HIDDEN, "signature": HIDDEN,
                                 "access_token": HIDDEN})
        self.assertEqual(payload["secret"], "s")

    def test_hides_other_spellings_of_secret_keys(self):
        for key in ("accessToken", "botToken", "refresh_token", "tokens", "access_tokens", "api-key", "x-api-key",
                    "apiKey", "private_key", "privateKey", "pwd", "session", "clientSecret", "Set-Cookie",
                    "cookies", "passwords", "userpassword", "clientsecret", "signatures", "digests"):
            with self.subTest(key=key):
                self.assertEqual(redact({key: "v"}), {key: HIDDEN})

    def test_keeps_ordinary_service_fields(self):
        payload = {"case": "c", "action": "transfer", "owner": "o", "submission_verified": True, "text": "Заметка",
                   "calls": [{"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}],
                   "keyword": "k", "monkey": 1, "tokenizer_name": "x", "possession": "p",
                   "facts": {"session_id": "yoga-1", "service": "yoga"}}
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
