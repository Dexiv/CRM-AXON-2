"""Calendar evidence must survive retries without inventing dates, clocks or zones."""
from unittest import TestCase
from unittest.mock import Mock

from .core import reasoning
from .test_reasoning import change, request, update


class CalendarEvidence(TestCase):
    def test_repeated_incorrect_month_cannot_advance_a_priced_turn(self):
        packet = request("с 12.01.2027 по 15.01.2027")
        wrong = update(change("first", "2027-02-12", "12"), change("last", "2027-02-15", "15"))
        second = Mock(return_value=True)
        result = reasoning.interpret(packet, Mock(return_value=wrong), verify=second, priced=True)
        self.assertEqual((result.intent, result.patch, result.reason), ("handoff", {}, "invalid_response"))
        second.assert_not_called()

    def test_short_evidence_is_bound_to_its_position(self):
        for text, fragment, raw in (
            ("📅 2027-04-13", "13", "2027-03-13"),
            ("12/4/2027", "12", "2027-05-12"),
            ("03.12.2027", "12", "2027-12-12"),
            ("13 марта 2027", "3", "2027-03-03"),
            ("08.12.2027", "8", "2027-12-08"),
            ("12.03.2027, затем 15.04.2028", "12", "2028-03-12"),
            ("8–12.02.2027", "8", "2027-01-08"),
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                reasoning.checked(request(text), update(change("first", raw, fragment)), 1)
        result = reasoning.checked(request("📅 08.12.2027"), update(change("first", "2027-12-08", "08")), 1)
        self.assertEqual(result.patch["first"], "2027-12-08")

    def test_shared_quote_must_account_for_the_whole_explicit_range(self):
        for text in ("08.02.2027 — 12.02.2027", "2027-02-08 – 2027-02-12", "8–12.02.2027",
                     "с 8/02 по 12/02/2027"):
            with self.subTest(text=text):
                first = change("first", "2027-02-08", text)
                last = change("last", "2027-02-12", text)
                self.assertEqual(reasoning.checked(request(text), update(first, last), 1).patch,
                                 {"first": first["value"], "last": last["value"]})
                for wrong in (update(first), update(first, dict(last, value="2027-03-12"))):
                    with self.assertRaises(ValueError):
                        reasoning.checked(request(text), wrong, 1)

    def test_prior_numeric_range_requires_one_unambiguous_year_and_exact_month(self):
        prior = {"text": "С 08.02 по 12.02", "asked": "first"}
        first = change("first", "2027-02-08", "2027")
        last = change("last", "2027-02-12", "2027")
        packet = request("2027, с открыткой", asked=["first"], prior=prior)
        self.assertEqual(reasoning.checked(packet, update(first, last), 1).patch["last"], "2027-02-12")
        with self.assertRaises(ValueError):
            reasoning.checked(packet, update(first, dict(last, value="2027-04-12")), 1)
        for text in ("2027 или 2028", "2027-05-12", "08.02.2027"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                reasoning.checked(request(text, asked=["first"], prior=prior), update(first, last), 1)

    def test_timestamp_requires_the_explicit_time_and_offset(self):
        value = "2027-02-10T09:30:00+06:00"
        for text in (value, "10.02.2027 9:30 +06:00", "10.02.2027", "10.02.2027 09:30",
                     "10.02.2027 9:31 +06:00", "10.02.2027 9:30 +05:00"):
            with self.subTest(text=text):
                packet = request(text)
                packet["fields"].append({"id": "when", "type": "datetime"})
                answer = update(change("when", value, text))
                if text in (value, "10.02.2027 9:30 +06:00"):
                    self.assertEqual(reasoning.checked(packet, answer, 1).patch, {"when": value})
                else:
                    with self.assertRaises(ValueError):
                        reasoning.checked(packet, answer, 1)
