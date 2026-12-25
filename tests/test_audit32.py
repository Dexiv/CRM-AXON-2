"""Independent 0.32 grading checks. No network or credentials."""
from copy import deepcopy
from datetime import date, timedelta
import json
from unittest import TestCase

import pilot32 as run
from axon.core import period_review, reasoning
from axon.core.proposal import Proposal


class PeriodGuard(TestCase):
    def setUp(self):
        self.packet = dict(draft_quote=True, text="Перенесите на 12–15 октября",
                           fields=[dict(id="a", type="date"), dict(id="b", type="date")],
                           facts={"a":"2027-03-05", "b":"2027-03-07"})
        self.original = Proposal("clarify", {}, "model_clarification", 1)

    def test_gate_is_only_for_an_open_draft_with_both_dates(self):
        for delta in (dict(missing=["c"]), dict(error="untrusted"), dict(origin="reply"),
                      dict(asked=["x"]), dict(clarification={"asked":"a"}), dict(draft_quote=False),
                      dict(text="2027-03-08 — 2027-03-10"), dict(text="12–15 октября?"),
                      dict(fields=[*self.packet["fields"],dict(id="c",type="date")]),
                      dict(fields=[dict(id="a", type="date",private=True),self.packet["fields"][1]])):
            self.assertFalse(period_review.eligible(self.packet | delta))
        self.assertEqual(period_review.eligible(self.packet), ("a","b"))

    def test_reading_does_not_supply_data_or_authorize_action(self):
        for label, expected in (("staff","model_handoff"),("other","model_clarification"),
                                ("range","model_clarification"),("update","verification_failed")):
            p = period_review.review(self.packet,self.original,
                                     lambda _: dict(intent=label, ask="", changes=[]))
            self.assertEqual((p.patch,p.spans,p.ask,p.reason,p.attempts), ({},{},"",expected,2))
            self.assertEqual(bool(p.review_period),label=="range")

    def test_unaccounted_numbers_do_not_become_a_date_value(self):
        for text, raw, key, expected in (("Twin 10–12 мая","Twin","type",True),
                                        ("возраст 5, 9","5, 9","ages",False),
                                        ("новая дата 2027-02-02","2027-02-02","a",False),
                                        ("с 4 до 9 мая 2027","2027-05-04","a",True)):
            p = Proposal("update", {key:raw}, "model_fields",1,{key:(0,len(text))})
            self.assertEqual(reasoning.unresolved_period(text,p,["a","b"]),expected)

    def test_each_omitted_endpoint_across_month_and_year_boundaries(self):
        for offset in range(366):
            start = date(2027,1,1) + timedelta(days=offset)
            end = start + timedelta(days=1 + offset % 14)
            for fmt in ("%Y-%m-%d","%d.%m.%Y","%d/%m/%Y"):
                tokens = [day.strftime(fmt) for day in (start,end)]
                text = " → ".join(tokens)
                for key, token, day in zip(("a","b"), tokens, (start,end)):
                    pos = text.index(token)
                    p = Proposal("update",{key:day.isoformat()},"model_fields",1,
                                 {key:(pos,pos+len(token))})
                    self.assertTrue(reasoning.unresolved_period(text,p,["a","b"],has_offer=True))
                    single = Proposal("update",p.patch,p.reason,1,{key:(0,len(token))})
                    self.assertFalse(reasoning.unresolved_period(token,single,["a","b"],has_offer=True))


class Protocol(TestCase):
    def test_bank_and_control_are_distinct_and_have_no_scripts_on_wire(self):
        expected, actual = run.suite(True), run.suite()
        self.assertEqual(len(expected),10)
        self.assertEqual(sum(len(c["turns"]) for c in expected[:6]),24)
        for case in expected:
            for step in case["turns"]:
                self.assertTrue(step.pop("script"))
        self.assertEqual(expected,actual)
        self.assertEqual(actual[6]["turns"],actual[8]["turns"])
        self.assertEqual(actual[1]["turns"][:2],actual[-1]["turns"][:2])
        first, change, last = actual[-1]["turns"][1:]
        self.assertEqual(first["facts"],change["facts"])
        self.assertNotIn("quote_kgs",change)
        self.assertEqual(last["quote_kgs"],"15000.00")

    def test_correction_hold_needs_one_change_and_a_delivered_question(self):
        target = dict(ask=["rooms","check_in","check_out"],facts=dict(adults=3,children_ages="none"),mode="auto")
        previous = dict(target["facts"],adults=2)
        receipt = "Спасибо, учту. Остальные детали можно прислать, когда будет удобно."
        audit = dict(deferred_question="rooms", deferred_event="prior", kept_after_correction=True,
                     question_selection={"reason":"no_safe_alternative", "default":"check_in"},
                     interpretation=dict(requested="",usage=dict(checks=[dict(phase="verification",code="verified")])))
        values = [target,previous,"prior","rooms",audit,dict(reply=receipt, missing=target["ask"]),
                  [dict(author="assistant",body=receipt)]]
        self.assertTrue(run.pilot.valid_deferral(*values,profile="hotel"))
        for index, bad in ((1,dict(adults=2)),(1,dict(previous,children_ages="7")),
                           (1,target["facts"]),(2,"different"),(3,None),(4,dict(audit,interpretation={})),
                           (5,dict(values[5],missing=["rooms"])),(6,[])):
            changed = deepcopy(values)
            changed[index] = bad
            self.assertFalse(run.pilot.valid_deferral(*changed,profile="hotel"))

    def test_report_recomputes_from_immutable_records(self):
        if not run.SUMMARY.exists():
            self.skipTest("live report not yet written")
        report = run.report()
        self.assertEqual(report,json.loads(run.SUMMARY.read_bytes()))
        raw = json.loads(run.TRIAL.read_bytes())
        for name,v in report["results"].items():
            self.assertEqual(v["new"]["planned_turns"],24)
            self.assertEqual(v["controls"]["planned_turns"],20)
            self.assertEqual(v["new"]["staff_planned"],1)
            self.assertEqual(v["billing"]["calls"],
                sum(len(t["calls"]) for r in raw["rows"][name] for t in r["turns"]))
