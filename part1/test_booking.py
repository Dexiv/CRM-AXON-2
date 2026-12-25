import unittest
from datetime import datetime, timedelta, timezone

import stand  # noqa: F401  puts the CRM core on the path
from booking import booking_state

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def op(kind="manual_confirm", state="succeeded", receipt="fixture:EX-1001", minutes=1, pk="o1"):
    return {"id": pk, "kind": kind, "state": state, "receipt": receipt, "created_at": NOW - timedelta(minutes=minutes)}


def decision(pk="o1", by="demo", reason="Подтверждено в Exely"):
    return {"operation": pk, "by": by, "reason": reason, "created_at": NOW}


class State(unittest.TestCase):
    def test_no_booking_operation(self):
        self.assertEqual(booking_state([], [], now=NOW, admin=True)["status"], "none")

    def test_confirmed_by_staff_with_its_number_author_and_reason(self):
        state = booking_state([op()], [decision()], now=NOW, admin=True)
        self.assertEqual((state["status"], state["source"], state["reference"], state["system"], state["by"], state["reason"]),
                         ("confirmed", "staff", "EX-1001", "fixture", "demo", "Подтверждено в Exely"))

    def test_the_reason_is_for_the_administrator_only(self):
        self.assertIsNone(booking_state([op()], [decision()], now=NOW, admin=False)["reason"])

    def test_confirmed_by_the_supplier(self):
        state = booking_state([op(kind="reserve", receipt="exely:R-77")], [], now=NOW, admin=True)
        self.assertEqual((state["status"], state["source"], state["reference"], state["by"]), ("confirmed", "supplier", "R-77", None))

    def test_a_reserve_without_a_result_is_unresolved_and_stalls_after_15_minutes(self):
        fresh = booking_state([op(kind="reserve", state="pending", receipt="", minutes=5)], [], now=NOW, admin=True)
        self.assertEqual((fresh["status"], fresh["open"][0]["stalled"]), ("unresolved", False))
        old = booking_state([op(kind="reserve", state="pending", receipt="", minutes=16)], [], now=NOW, admin=True)
        self.assertTrue(old["open"][0]["stalled"])
        unknown = booking_state([op(kind="reserve", state="unknown", receipt="", minutes=1)], [], now=NOW, admin=True)
        self.assertTrue(unknown["open"][0]["stalled"])

    def test_only_failed_attempts(self):
        self.assertEqual(booking_state([op(kind="reserve", state="failed", receipt="")], [], now=NOW, admin=True)["status"], "failed")

    def test_the_request_operation_is_not_a_booking(self):
        self.assertEqual(booking_state([op(kind="request", receipt="sub")], [], now=NOW, admin=True)["status"], "none")


if __name__ == "__main__":
    unittest.main()
