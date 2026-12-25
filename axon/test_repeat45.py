"""Double reading of a repeated quantity. No business-specific matching in the interpreter."""
from functools import partial
from unittest import TestCase
from unittest.mock import patch

from .core import model_transport, reasoning, validation_trace
from .test_model_transport import packet, answer, change


class VerifiedMemoryTests(TestCase):
    def setUp(self):
        self.data=packet(text="Белые розы, две штуки, код demo-1",facts={"count":2},missing=["color","kind"])
        self.data["fields"].extend([
            dict(type="number",id="count",title="Штук",min=1,max=20),
            dict(type="text",id="code",title="Код",max_length=30)])
        self.common=[change("color","Белый","Белые"),change("kind","Розы","розы"),change("code","demo-1","demo-1")]
        self.old=change("count","2","две штуки")

    def read(self,left,right):
        with patch.object(model_transport,"_invoke",return_value=answer(changes=right)), \
                validation_trace.capture(self.data) as events:
            result=reasoning.interpret(self.data,lambda packet:answer(changes=left),priced=True,
                    verify=partial(model_transport.review,complete=True,check_coverage=True))
        self.codes=[e["code"] for e in events]
        return result

    def test_either_reader_can_omit_a_repeated_quantity_without_rewriting_it(self):
        a,b=self.common,self.common+[self.old]
        for left,right in ((a,b),(b,a)):
            result=self.read(left,right)
            self.assertEqual(result.patch,{"color":"Белый","kind":"Розы","code":"demo-1"})
            self.assertEqual(set(result.spans),set(result.patch))
            self.assertIn("known_repeat",self.codes)
            self.assertTrue(result.coverage_gap)

    def test_expired_prompt_requires_one_gap_and_independent_new_fields(self):
        self.data.update(asked=[],missing=["color"])
        a,b=self.common,self.common+[self.old]
        self.assertEqual(self.read(a,b).patch,{"color":"Белый","kind":"Розы","code":"demo-1"})
        self.assertIn("known_repeat",self.codes)
        for missing in ([],["color","kind"],["size"]):
            self.data.update(missing=missing)
            self.assertEqual(self.read(a,b).intent,"handoff")
        self.data.update(missing=["color"])
        self.assertEqual(self.read(a[:1],a[:1]+[self.old]).intent,"handoff")

    def test_new_or_changed_quantity_never_becomes_a_repeat(self):
        for facts in ({},{"count":3},{"count":"2"}):
            self.data["facts"]=facts
            for left,right in ((self.common,self.common+[self.old]),(self.common+[self.old],self.common)):
                result=self.read(left,right)
                self.assertEqual(result.intent,"handoff")
                self.assertFalse(result.patch)
                self.assertIn("field_set_mismatch",self.codes)

    def test_omitted_new_field_or_pending_choice_blocks_merge(self):
        for omitted in (self.common[:-1],self.common[1:]):
            self.assertEqual(self.read(self.common+[self.old],omitted).intent,"handoff")
        for flag in ("draft_quote","clarification","error","recent_guide"):
            self.data[flag]=True
            self.assertEqual(self.read(self.common+[self.old],self.common).intent,"handoff")
            self.data.pop(flag)

    def test_same_code_from_another_subject_is_not_verified(self):
        self.data["text"]="Белые розы, две штуки, код demo-1, раньше был demo-1."
        a=self.common[:2]+[change("code","demo-1","код demo-1")]
        b=self.common[:2]+[change("code","demo-1","был demo-1")]
        self.assertEqual(self.read(a+[self.old],b).intent,"handoff")
        self.assertIn("evidence_mismatch",self.codes)

    def test_conflicting_quantity_cannot_hide_behind_different_known_fields(self):
        self.data.update(text="Белые розы. Не надо 2 штуки. Надо 4 штуки.",
                         facts={"color":"Белый","kind":"Розы"},asked=["count"],missing=["count"])
        count=change("count","2","2 штуки")
        result=self.read([self.common[0],count],[self.common[1],count])
        self.assertEqual(result.intent,"handoff")
        self.assertFalse(result.patch)
        self.assertNotIn("known_repeat",self.codes)

    def test_shared_value_disagreement_still_blocks_all_facts(self):
        self.data["text"]+=" и demo-2"
        other=self.common[:2]+[change("code","demo-2","demo-2")]
        self.assertEqual(self.read(self.common,other+[self.old]).intent,"handoff")
        self.assertIn("value_mismatch",self.codes)
