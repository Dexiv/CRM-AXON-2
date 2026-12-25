"""3.2.1–6. Switch between web requests after one CRM submission.

Only the model HTTP response is scripted. The server selects the case, validates
the proposed facts and obtains each price from the published fixture catalogue.
"""
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_prompt_flow as flow
from .core import openai_provider
from .models import (Audit, Case, CaseEvent, Conversation, Customer, Message, Offer,
                     Operation, Outbox)
from .test_api import STAY, accept, command
from .test_multicase_flow import Routing


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class SwitchAfterSubmission(Routing, TestCase):
    packet = flow.PromptRoute.packet

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="synthetic"))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def submit_first(self, fields):
        offer = self.issue(fields)
        accepted = self.send(accept(offer))
        self.first = accepted["case_id"]
        self.original = self.read(self.first)
        self.assertEqual(self.original["stage"], "requested")
        self.assertEqual(self.original["fields"], fields | {"contact": "lab@example.invalid"})
        self.operation = Operation.objects.values().get()
        self.assertEqual(str(self.operation["offer_id"]), offer["id"])

    def new_request(self, text, missing, *changes):
        event = command("new_case")
        created = self.send(event)
        case = created["case_id"]
        self.assertTrue(self.send(event)["duplicate"])
        empty = self.read(case)
        self.assertEqual((empty["revision"], empty["fields"], empty["messages"], empty["offer"]),
                         (0, {}, [], None))
        self.assertEqual(Case.objects.get(pk=case).focus, {})
        self.transport.assert_not_called()

        self.transport.return_value = flow.proposal(*changes)
        result = self.send(command("message", text=text, case_id=case))
        self.assertEqual((result["mode"], result["missing"]), ("auto", [missing]))
        packet = self.packet(0)
        self.assertEqual((packet["text"], packet["facts"], packet["asked"]), (text, {}, []))
        self.assertNotIn("contact", {spec["id"] for spec in packet["fields"]})
        self.transport.reset_mock()
        detail = self.read(case)
        self.assertEqual([m["author"] for m in detail["messages"]], ["client", "assistant"])
        self.assertEqual(detail["messages"][0]["body"], text)
        self.assertEqual(detail["messages"][1]["body"], result["reply"])
        self.assertEqual(Case.objects.get(pk=case).focus["question"]["key"], missing)
        return case, detail["messages"][1]["seq"]

    @staticmethod
    def snapshot():
        return {table.__name__: list(table.objects.order_by("pk").values())
                for table in (Conversation, Customer, Case, CaseEvent, Message, Audit, Outbox, Offer, Operation)}

    def rejected(self, body, error):
        before = self.snapshot()
        result = self.send(body, 409)
        self.assertEqual(result["error"], error)
        self.transport.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        return result

    def answer(self, case, seq, facts, field, number, total):
        event = command("message", text=str(number), reply_to_seq=seq)
        self.transport.return_value = flow.proposal((field, str(number), str(number)))
        result = self.send(event)
        self.assertEqual((result["case_id"], result["stage"], result["mode"]), (case, "offered", "auto"))
        packet = self.packet(0)
        self.assertEqual((packet["text"], packet["asked"], packet["facts"]), (str(number), [field], facts))
        self.assertEqual((result["offer"]["total"], result["offer"]["currency"]), (total, "KGS"))
        self.assertTrue(result["offer"]["simulation"])
        self.assertNotIn("?", result["reply"])
        self.transport.reset_mock()
        self.assertTrue(self.send(event)["duplicate"])
        self.transport.assert_not_called()
        current = self.read(case)
        self.assertEqual(current["fields"], facts | {field: number})
        self.assertEqual(current["offer"], result["offer"])
        self.assertEqual(len(current["messages"]), 4)
        trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.assertEqual((trace["case"], trace["reply_to_seq"]), (case, seq))
        self.assertNotIn("asked", trace)
        self.rejected(command("message", text=str(number), reply_to_seq=seq), "stale_question")

    def switch(self, earlier, later):
        left, right = earlier[0], later[0]
        before = self.read(right)
        for text in ("2", "Отмените, пожалуйста.", "Can we change it?"):
            selection = self.rejected(command("message", text=text), "case_required")
            self.assertTrue(selection["selection_required"])
            self.assertEqual([row["case_id"] for row in selection["cases"]], [self.first, left, right])
            self.assertEqual(selection["question"].count("?"), 1)
            self.assertNotIn("reply", selection)
        self.rejected(command("message", text="2", reply_to_seq=earlier[1], case_id=right), "case_mismatch")
        self.answer(*earlier)
        self.assertEqual(self.read(right), before)
        quoted = self.read(left)
        self.answer(*later)
        self.assertEqual(self.read(left), quoted)
        self.assertEqual(self.read(self.first), self.original)
        self.assertEqual(Operation.objects.values().get(), self.operation)
        self.assertEqual(CaseEvent.objects.filter(kind="consent").get().case_id, self.operation["case_id"])

    def test_hotel_two_stays_with_distinct_dates_and_no_contact_copy(self):
        self.submit_first(STAY)
        rooms = self.new_request("2027-03-05 to 2027-03-07, two adults, no children", "rooms",
                                 ("check_in", "2027-03-05", "2027-03-05"),
                                 ("check_out", "2027-03-07", "2027-03-07"),
                                 ("adults", "2", "two adults"), ("children_ages", "none", "no children"))
        adults = self.new_request("2027-03-10 — 2027-03-13, бир бөлмө, балдар жок", "adults",
                                  ("check_in", "2027-03-10", "2027-03-10"),
                                  ("check_out", "2027-03-13", "2027-03-13"),
                                  ("rooms", "1", "бир бөлмө"), ("children_ages", "none", "балдар жок"))
        trip = dict(check_in="2027-03-05", check_out="2027-03-07", adults=2, children_ages="none")
        other = dict(check_in="2027-03-10", check_out="2027-03-13", rooms=1, children_ages="none")
        self.switch((*rooms, trip, "rooms", 1, "10000.00"), (*adults, other, "adults", 2, "15000.00"))

    def test_sport_same_question_different_rates_and_session(self):
        self.open("sport")
        self.submit_first(dict(kind="membership", service="yoga", participants=4))
        lesson = self.new_request("На занятие по йоге, slot-1", "participants",
                                  ("kind", "class", "занятие"), ("service", "yoga", "йоге"),
                                  ("session_id", "slot-1", "slot-1"))
        passes = self.new_request("Yoga membership please", "participants",
                                  ("service", "yoga", "Yoga"), ("kind", "membership", "membership"))
        session = dict(kind="class", service="yoga", session_id="slot-1")
        membership = dict(kind="membership", service="yoga")
        self.switch((*lesson, session, "participants", 2, "1000.00"),
                    (*passes, membership, "participants", 3, "9000.00"))

    def transfer(self, case, seq):
        pending = self.read(case)
        quoted_reply = command("message", text="2", reply_to_seq=seq)
        self.send(command("handoff", case_id=self.first))
        self.assertEqual(self.read(case)["mode"], "waiting")
        self.rejected(quoted_reply, "stale_question")
        employee, _ = self.employee("operator")
        self.send(command("take", case_id=self.first), client=employee)
        self.rejected(quoted_reply, "stale_question")
        result = self.send(command("message", case_id=case, text="2"))
        self.assertNotIn("reply", result)
        self.transport.assert_not_called()
        current = self.read(case)
        self.assertEqual(current["mode"], "human")
        self.assertEqual(current["messages"][:-1], pending["messages"])
        self.assertEqual((current["messages"][-1]["author"], current["messages"][-1]["body"]), ("client", "2"))
        self.assertEqual(current["fields"], pending["fields"])
        self.assertIsNone(current["offer"])
        self.assertEqual(self.read(self.first)["fields"], self.original["fields"])
        self.assertEqual(Operation.objects.values().get(), self.operation)

    def test_hotel_handoff_of_first_stops_second_question(self):
        self.submit_first(STAY)
        self.transfer(*self.new_request("2027-03-05 to 2027-03-07, one room, no children", "adults",
                                        ("check_in", "2027-03-05", "2027-03-05"),
                                        ("check_out", "2027-03-07", "2027-03-07"),
                                        ("rooms", "1", "one room"), ("children_ages", "none", "no children")))

    def test_sport_handoff_of_first_stops_second_question(self):
        self.open("sport")
        self.submit_first(dict(kind="class", service="yoga", session_id="slot-1", participants=2))
        self.transfer(*self.new_request("Нужен абонемент на йогу", "participants",
                                        ("kind", "membership", "абонемент"), ("service", "yoga", "йогу")))
