"""One more independent reading cannot authorize a different date or scope."""
from unittest import TestCase
from unittest.mock import patch

from axon.core import post_intent
from axon.core.voice41 import price


class DateReview(TestCase):
    def setUp(self):
        self.packet=dict(previous="Please shift the end by a night",text="The one ending in March",
            selected=None,fields=[dict(id="finish",type="date")],
            cases=[dict(number=1,facts=dict(finish="2027-03-07")),
                   dict(number=2,facts=dict(finish="2027-04-07"))])
        self.shift=dict(intent="change",ask="1",voice="en",changes=[
            dict(field="finish",value="+1D",evidence=self.packet["previous"])])
        self.ask=dict(intent="clarify",ask="",voice="en",changes=[])

    def review(self,*votes):
        with patch.object(post_intent.model_transport,"_invoke",side_effect=votes) as invoke:
            result=post_intent.interpret(self.packet)
            self.assertEqual(invoke.call_count,len(votes))
            return result

    def test_same_date_and_target(self):
        result=self.review(self.shift,self.ask,self.shift)
        self.assertEqual(result.patch,{"finish":"2027-03-08"})
        self.assertEqual(result.target,1)

    def test_other_target_or_uncertainty(self):
        for last in (self.ask,dict(self.shift,ask="2"),dict(self.ask,intent="keep")):
            self.assertEqual(self.review(self.shift,self.ask,last).intent,"clarify")

    def test_price_boundary_is_not_a_vote(self):
        self.assertNotEqual(self.review(self.shift,dict(self.ask,intent="clarify_estimate")).intent,"change")
        self.packet["estimate_only"]=True
        self.assertNotEqual(self.review(self.shift,self.ask).intent,"change")

    def test_one_request_for_brevity_preserves_full_amount(self):
        full=dict(self.ask,intent="consult",ask="total:1")
        short=dict(full,voice="en:brief")
        for votes in ((full,short),(short,full)):
            self.assertEqual(self.review(*votes).voice,"en:brief")
        self.assertLessEqual(len(price("total","en",False,1,"10000.00","KGS")),40)

