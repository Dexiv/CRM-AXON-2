import unittest
from uuid import uuid4

import stand  # noqa: F401  puts the CRM core on the path
from transfer import LIMIT, parse_batch, signature


def item(**kw):
    return {"chat_id": str(uuid4()), "expected_owner": str(uuid4()), "expected_epoch": 3, "event_id": str(uuid4()), **kw}


class Batch(unittest.TestCase):
    def test_accepts_a_batch_and_keeps_the_order(self):
        target, items = str(uuid4()), [item(), item()]
        self.assertEqual(parse_batch({"target": target, "items": items}), (target, items))

    def test_refuses_empty_too_long_and_extra_keys(self):
        target = str(uuid4())
        for bad in ({"target": target, "items": []}, {"target": target, "items": [item() for _ in range(LIMIT + 1)]},
                    {"target": target, "items": [item()], "note": "x"}, {"items": [item()]}, {"target": target, "items": "x"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_batch(bad)

    def test_refuses_bad_items(self):
        target = str(uuid4())
        for bad in (item(expected_epoch=-1), item(expected_epoch="3"), item(expected_epoch=True), item(chat_id="x"),
                    item(event_id=str(uuid4()).upper()), {**item(), "extra": 1}, "chat"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_batch({"target": target, "items": [bad]})

    def test_one_conversation_and_one_key_per_batch(self):
        target, first = str(uuid4()), item()
        with self.assertRaises(ValueError):
            parse_batch({"target": target, "items": [first, item(chat_id=first["chat_id"])]})
        with self.assertRaises(ValueError):
            parse_batch({"target": target, "items": [first, item(event_id=first["event_id"])]})


class Signature(unittest.TestCase):
    def test_does_not_depend_on_the_expected_epoch(self):
        """A retry after a stale refusal sends the refreshed owner and epoch under the original key."""
        actor, chat, target = uuid4(), uuid4(), uuid4()
        self.assertEqual(signature(actor, chat, target), signature(str(actor), str(chat), str(target)))

    def test_differs_by_actor_and_target(self):
        actor, chat, target = uuid4(), uuid4(), uuid4()
        self.assertNotEqual(signature(actor, chat, target), signature(uuid4(), chat, target))
        self.assertNotEqual(signature(actor, chat, target), signature(actor, chat, uuid4()))


class Locks(unittest.TestCase):
    """An employee must not be able to lock conversations of others by naming their ids."""

    def test_an_administrator_locks_every_named_conversation(self):
        from transfer import lockable_ids
        self.assertEqual(lockable_ids("admin", ["a", "b"], owned=set(), replayed=set()), ["a", "b"])

    def test_an_employee_locks_only_own_conversations_and_own_replays(self):
        from transfer import lockable_ids
        self.assertEqual(lockable_ids("employee", ["a", "b", "c"], owned={"a"}, replayed={"c"}), ["a", "c"])
        self.assertEqual(lockable_ids("employee", ["b"], owned=set(), replayed=set()), [])


if __name__ == "__main__":
    unittest.main()
