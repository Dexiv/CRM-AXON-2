import unittest
from uuid import uuid4

import stand
from inbox import parse_list_query
from test_inbox import Query
from workbench import routing


class OperatorRoute(unittest.TestCase):
    def route(self, **kw):
        default=dict(visible=True,mode="human",owner="me",me="me",role="employee",closed=False,
                     sale=False,kind="open",review=False,lifecycle="current")
        return routing(**{**default,**kw})

    def test_queue_only_never_discloses_private_work(self):
        private=dict(visible=False,mode="waiting",owner=None,booking="review",latest_change="pending",
                     review=True,kind="lost",submitted=True,operation_open=True)
        self.assertEqual(self.route(**private)["code"],"takeover")
        self.assertEqual(self.route(**{**private,"mode":"auto","sale":True})["code"],"sales")
        self.assertEqual(self.route(**{**private,"closed":True})["code"],"restricted")

    def test_safety_priorities(self):
        self.assertEqual(self.route(role="admin",closed=True,kind="completed",booking="review")["code"],"resolve_booking")
        self.assertEqual(self.route(booking="review")["code"],"admin_booking")
        self.assertEqual(self.route(role="admin",booking="waiting")["code"],"wait_booking")
        self.assertEqual(self.route(operation_open=True,kind="lost")["code"],"resolve_operation")
        self.assertEqual(self.route(role="admin",closed=True,latest_change="pending")["code"],"blocked_change")
        self.assertEqual(self.route(role="admin",latest_change="pending",booking="confirmed")["code"],"blocked_change")
        self.assertEqual(self.route(role="admin",latest_change="pending")["code"],"review_change")
        self.assertEqual(self.route(latest_change="pending")["code"],"admin_change")
        self.assertEqual(self.route(latest_change="draft")["code"],"draft_change")
        self.assertEqual(self.route(previous_change="pending")["code"],"replacement")

    def test_review_is_not_reopen_or_close(self):
        self.assertEqual(self.route(kind="lost",review=True,closed=True)["code"],"review_loss")
        self.assertEqual(self.route(kind="lost")["code"],"lost")
        self.assertEqual(self.route(kind="completed")["code"],"completed")
        self.assertIsNone(self.route(closed=True)["target"])
        self.assertEqual(self.route(lifecycle="cancelled")["code"],"cancelled")
        self.assertEqual(self.route(lifecycle="replaced")["code"],"replaced")

    def test_roles_and_evidence(self):
        self.assertEqual(self.route(role="admin",owner="disabled",owner_unavailable=True)["code"],"recovery")
        self.assertEqual(self.route(owner="other",owner_unavailable=True)["code"],"other_owner")
        self.assertEqual(self.route(mode="auto",owner=None,sale=True,role="admin")["code"],"sales_admin")
        self.assertEqual(self.route(mode="auto",owner=None,pending=True)["code"],"pending")
        self.assertEqual(self.route(submitted=True,priced=True)["code"],"review_request")
        self.assertEqual(self.route(submitted=True,priced=False)["code"],"review_stage")
        self.assertEqual(self.route(booking="failed")["code"],"failed_booking")
        self.assertEqual(self.route(booking="confirmed")["code"],"booked")
        self.assertEqual(self.route()["code"],"collect")


class ExactDialogue(unittest.TestCase):
    def test_exact_uuid(self):
        expected=uuid4()
        self.assertEqual(parse_list_query(Query(chat=str(expected)))["chat"],expected)

    def test_exact_invalid_and_mixed_cursor(self):
        key=str(uuid4())
        for q in ({"chat":""},{"chat":"../"},{"chat":[key,key]},{"chat":key,"filter":"mine"},{"chat":key,"limit":"1"}):
            with self.subTest(q=q),self.assertRaises(ValueError):
                parse_list_query(Query(q))
