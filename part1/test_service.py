import unittest
from datetime import datetime, timedelta, timezone

import stand  # noqa: F401  puts the CRM core on the path
from service import NOTE_LIMIT, clean_due, clean_note, is_overdue

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


class Note(unittest.TestCase):
    def test_trims_and_keeps_the_text(self):
        self.assertEqual(clean_note("  Перезвонить гостю после 15:00  "), "Перезвонить гостю после 15:00")

    def test_keeps_line_breaks_inside(self):
        self.assertEqual(clean_note("Первое\nВторое"), "Первое\nВторое")

    def test_limit_is_counted_after_trimming(self):
        self.assertEqual(len(clean_note(" " + "я" * NOTE_LIMIT + " ")), NOTE_LIMIT)

    def test_refuses_empty_long_and_non_text(self):
        for bad in ("", "   ", "я" * (NOTE_LIMIT + 1), None, 5, ["текст"], "a\x00b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_note(bad)


class Due(unittest.TestCase):
    def test_none_clears_the_due_date(self):
        self.assertIsNone(clean_due(None))

    def test_normalizes_to_utc(self):
        self.assertEqual(clean_due("2026-12-25T18:00:00+06:00"), "2026-12-25T12:00:00+00:00")
        self.assertEqual(clean_due("2026-12-25T12:00:00Z"), "2026-12-25T12:00:00+00:00")

    def test_refuses_local_time_without_zone_and_garbage(self):
        for bad in ("2026-12-25T12:00:00", "завтра", "", 1735128000, "1999-01-01T00:00:00Z", "2101-01-01T00:00:00Z", "x" * 80):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                clean_due(bad)


class Overdue(unittest.TestCase):
    past, future = NOW - timedelta(minutes=1), NOW + timedelta(minutes=1)

    def test_open_case_past_due_is_overdue(self):
        self.assertTrue(is_overdue(self.past, NOW, closed=False, kind="open"))

    def test_no_due_or_future_due_is_not_overdue(self):
        self.assertFalse(is_overdue(None, NOW, closed=False, kind="open"))
        self.assertFalse(is_overdue(self.future, NOW, closed=False, kind="open"))

    def test_closed_completed_or_lost_cases_are_never_overdue(self):
        self.assertFalse(is_overdue(self.past, NOW, closed=True, kind="open"))
        self.assertFalse(is_overdue(self.past, NOW, closed=False, kind="completed"))
        self.assertFalse(is_overdue(self.past, NOW, closed=False, kind="lost"))



class Caps(unittest.TestCase):
    """Service records are append-only: a loop of writes must not grow one case's log without bound."""

    def test_the_same_due_date_again_is_refused(self):
        from axon.core.common import Conflict
        from service import due_change
        with self.assertRaises(Conflict) as caught:
            due_change("2027-01-01T10:00:00+00:00", "2027-01-01T10:00:00+00:00", 3)
        self.assertEqual(str(caught.exception), "due_unchanged")
        with self.assertRaises(Conflict):
            due_change(None, None, 0)

    def test_a_case_has_a_bounded_number_of_due_changes(self):
        from axon.core.common import Conflict
        from service import DUE_CHANGES, due_change
        due_change(None, "2027-01-01T10:00:00+00:00", DUE_CHANGES - 1)
        with self.assertRaises(Conflict) as caught:
            due_change(None, "2027-01-01T10:00:00+00:00", DUE_CHANGES)
        self.assertEqual(str(caught.exception), "due_limit")

    def test_a_case_has_a_bounded_number_of_notes(self):
        from axon.core.common import Conflict
        from service import NOTES_PER_CASE, note_allowed
        note_allowed(NOTES_PER_CASE - 1)
        with self.assertRaises(Conflict) as caught:
            note_allowed(NOTES_PER_CASE)
        self.assertEqual(str(caught.exception), "note_limit")


if __name__ == "__main__":
    unittest.main()
