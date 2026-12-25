import unittest
from datetime import datetime, timezone
from uuid import uuid4

import stand  # noqa: F401  puts the CRM core on the path
from queue_view import decode_cursor, encode_cursor, next_step


class Cursor(unittest.TestCase):
    def test_round_trip_keeps_microseconds_and_zone(self):
        when, key = datetime(2026, 12, 24, 21, 5, 7, 123456, tzinfo=timezone.utc), uuid4()
        self.assertEqual(decode_cursor(encode_cursor(when, key)), (when, key))

    def test_refuses_malformed_cursors(self):
        for bad in ("", "x", "2026-12-24T21:05:07+00:00", "2026-12-24T21:05:07+00:00|not-a-uuid", "nonsense|" + str(uuid4()),
                    "2026-12-24T21:05:07|" + str(uuid4())):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                decode_cursor(bad)


class NextStep(unittest.TestCase):
    def step(self, **kw):
        base = dict(mode="human", assignee="me", me="me", role="employee", closed=False, review=False, kind="open", sale=False)
        return next_step(**{**base, **kw})

    def test_closed_and_finished_cases_need_nothing(self):
        self.assertEqual(self.step(closed=True), "Закрыто")
        self.assertEqual(self.step(kind="completed"), "Завершена")
        self.assertEqual(self.step(kind="lost"), "Отказ")

    def test_review_after_loss_comes_first(self):
        self.assertEqual(self.step(kind="lost", review=True), "Пересмотреть: гость подал заявку после отказа")

    def test_waiting_dialogue(self):
        self.assertEqual(self.step(mode="waiting", assignee=None), "Взять диалог")
        self.assertEqual(self.step(mode="waiting", assignee=None, role="admin"), "Ждёт сотрудника")

    def test_submitted_request_waiting_for_sales(self):
        # AXON 0.77 open_sales: a submitted request without an owner, still answered by the assistant.
        self.assertEqual(self.step(mode="auto", assignee=None, sale=True), "Взять заявку")
        self.assertEqual(self.step(mode="auto", assignee=None, sale=True, role="admin"), "Заявка ждёт сотрудника")
        self.assertEqual(self.step(mode="auto", assignee=None, sale=True, closed=True), "Закрыто")

    def test_owner_and_others(self):
        self.assertEqual(self.step(), "Ответить гостю и перевести этап")
        self.assertEqual(self.step(assignee="other", role="admin"), "У другого сотрудника")
        self.assertEqual(self.step(mode="auto", assignee=None), "Ассистент ведёт диалог")


if __name__ == "__main__":
    unittest.main()
