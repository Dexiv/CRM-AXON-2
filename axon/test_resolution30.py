"""3.2.1, 3.2.3–5. Blind resolution after a guide, including failure and disagreement."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from .core import guide_resolution, model_transport as model, openai_provider, reasoning, validation_trace
from .test_extraction24 import profile_packet
from .test_model_transport import answer, change, response

FIELD = "children_ages"
TEXT = "Балдар барбайт экен."
FIRST = answer("clarify", [], FIELD)
MISPLACED = answer("clarify", [], FIELD+"@ky")
REPORTED = answer("reported", [change(FIELD, "none", TEXT)])
STAFF = answer("staff", [])


def context(text=TEXT):
    data = profile_packet("hotel",text,{"adults":2},"check_in",["check_in","check_out",FIELD])
    data.update(recent_guide=FIELD, guides={FIELD:dict(scope="Approved scope",languages=["ky"])},
                quote_intake=True)
    return data


class Resolution(TestCase):
    def read(self, data, *steps):
        prior = deepcopy(data)
        with patch.dict("os.environ",AXON_OPENAI_MODEL="mock",AXON_OPENAI_API_KEY="fake"), patch.object(
                openai_provider,"_post",side_effect=[response(x) if type(x) is dict else x for x in steps]
                ) as http, validation_trace.capture(data) as events:
            result = reasoning.interpret(data,model.propose,statement_reader=model.read_statement,
                                           verify=model.review,priced=True)
        self.assertEqual(prior,data)
        self.assertLessEqual(http.call_count,3)
        self.assertEqual(http.call_count,len(steps))
        self.requests = [json.loads(c.args[0]) for c in http.call_args_list]
        self.codes = [e["code"] for e in events]
        return result

    def test_clarification_or_misplaced_reference_needs_two_whole_independent_readings(self):
        for first in (FIRST,MISPLACED,answer("clarify",[])):
            result = self.read(context(),first,REPORTED,REPORTED)
            self.assertEqual(result.patch,{FIELD:"none"})
            self.assertEqual(result.spans,{FIELD:(0,len(TEXT))})
            self.assertEqual(result.attempts,3)
            self.assertEqual(self.codes[-1],"statement_verified")
            _,second,third = self.requests
            self.assertEqual(second["input"],third["input"])
            self.assertNotEqual(second["instructions"],third["instructions"])
            self.assertEqual(set(json.loads(second["input"])),{"text","fields","field_guidance"})
            self.assertNotIn("Approved scope",str(second))

    def test_decline_or_uncertainty_can_pause_but_never_sets_absence(self):
        for label,text in (("withheld","I won't share the ages."),("undecided","Пока не знаю, поедут ли.")):
            vote = answer(label,[],FIELD)
            result = self.read(context(text),FIRST,vote,vote)
            self.assertEqual((result.reason,result.patch,result.ask),("pause",{},""))
            self.assertEqual(self.codes[-1],"statement_withheld" if label=="withheld" else "statement_deferred")
            self.assertEqual(result.withheld,FIELD if label=="withheld" else "")

    def test_disagreement_and_an_unrelated_statement_cannot_change_the_draft(self):
        other = answer("other",[])
        refusal = answer("withheld",[],FIELD)
        for steps in ((other,), (REPORTED,other), (refusal,REPORTED),
                      (REPORTED,refusal), (refusal,answer("undecided",[],FIELD))):
            result = self.read(context(),FIRST,*steps)
            self.assertEqual((result.intent,result.ask,result.patch),("clarify",FIELD,{}))
            self.assertEqual(result.attempts,1+len(steps))
        self.assertEqual(self.read(context("Нет."),FIRST,other).patch,{})

    def test_staff_has_priority_at_any_point(self):
        for steps in ((answer("handoff",[]),),(FIRST,STAFF),(MISPLACED,REPORTED,STAFF)):
            result = self.read(context(),*steps)
            self.assertEqual((result.reason,result.patch),("model_handoff",{}))

    def test_recognized_topic_on_abstention_can_only_request_a_clarification(self):
        result = self.read(context(),MISPLACED,answer("other",[]))
        self.assertEqual((result.intent,result.patch,result.ask),("clarify",{},FIELD))
        self.assertEqual(self.codes,["misplaced_guide","statement_check","statement_abstained"])

    def test_rejected_or_truncated_verdict_never_produces_a_fourth_call(self):
        for invalid in (answer("reported", [change(FIELD,"none",TEXT[:-1])]),
                        answer("reported", [change(FIELD,"unknown",TEXT)]),
                        answer("reported", [change("adults","1",TEXT)]),
                        answer("reported", []), answer("update",REPORTED["changes"]),
                        answer("withheld",[],"check_in"),answer("other",REPORTED["changes"]),
                        TimeoutError("private")):
            for steps in ((FIRST,invalid),(MISPLACED,REPORTED,invalid)):
                result = self.read(context(),*steps)
                self.assertEqual((result.intent,result.patch),("handoff",{}))

    def test_eligibility_is_narrow_and_preserves_other_clarifications(self):
        for extras in ({"missing":[FIELD]}, {"facts":{FIELD:"none"}}, {"origin":"source"},
                       {"recent_guide":None}, {"draft_quote":True}, {"text":"Maybe?"},
                       {"text":"12"}, {"error":"misplaced_guide"}, {"guides":{}},
                       {"clarification":{"asked":"check_in","text":"unknown"}}):
            self.assertFalse(guide_resolution.eligible(context() | extras))
        result = self.read(context(),answer("clarify",[],"check_out"))
        self.assertEqual(result.ask,"check_out")

    def test_generic_code_is_taken_only_from_the_profile(self):
        data = context("No extras for this order.")
        data.update(fields=[dict(id="extras",title="Extras",type="text",codes=["empty"],max_length=32),
                            dict(id="count",title="Count",type="number",min=1,max=10)],
                    missing=["count","extras"],asked=["count"],facts={},field_guidance={"extras":"No extras = empty"},
                    recent_guide="extras",guides={"extras":dict(scope="Extras",languages=["en"])})
        data.pop("quote_intake")
        fact = answer("reported",[change("extras","empty",data["text"])])
        result = self.read(data,answer("clarify",[]),fact,fact)
        self.assertEqual(result.patch,{"extras":"empty"})
        self.assertNotIn(FIELD,str(self.requests))
        self.assertNotIn('"none"',str(self.requests))
