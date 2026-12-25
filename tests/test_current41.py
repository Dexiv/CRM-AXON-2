"""An extra read may validate a correction, never a new operation or permission."""
from unittest import TestCase
from unittest.mock import patch

from axon.core import post_intent as reader, validation_trace


class CurrentEvidence(TestCase):
    def setUp(self):
        self.packet=dict(previous="Add one piece to one of my orders.",text="For the blue one make it four in total.",
                         selected=None,fields=[dict(id="units",type="number",min=1,max=12)],
                         cases=[dict(number=i,facts=dict(units=2)) for i in (1,2)])
        self.latest=self.edit("4",self.packet["text"])
        self.old=self.edit("+1N",self.packet["previous"])

    @staticmethod
    def edit(value,span,target="1"):
        return dict(voice="en",intent="change",ask=target,changes=[dict(field="units",value=value,evidence=span)])

    def run_reads(self,*votes):
        with patch.object(reader.model_transport,"_invoke",side_effect=votes) as mock, \
                validation_trace.capture(self.packet) as events:
            result=reader.interpret(self.packet)
        self.assertEqual(mock.call_count,len(votes))
        if len(votes)==3 and votes[0].get("intent"):
            self.assertEqual(mock.call_args.args[0], dict(self.packet,review_current=True))
        self.codes=[i["code"] for i in events]
        return result

    def test_latest_total_has_two_independent_citations(self):
        for a,b in [(self.latest,self.old),(self.old,self.latest)]:
            answer=self.run_reads(a,b,self.latest)
            self.assertEqual((answer.target,answer.patch),(1,{"units":4}))
            self.assertFalse(answer.increments)
            self.assertIn("current_verified",self.codes)

    def test_old_vote_or_question_cannot_resolve_the_conflict(self):
        for vote in (self.old,dict(intent="keep",ask="",changes=[]),dict(intent="clarify",ask="",changes=[]),
                     self.edit("4",self.packet["text"],"2"), ValueError("provider stopped")):
            self.assertEqual(self.run_reads(self.latest,self.old,vote).intent,"clarify")

    def test_ambiguous_or_wrong_scope_never_retried(self):
        for vote in (self.edit("4",self.packet["previous"]), self.edit("3",self.packet["text"])):
            # Neither magnitude occurs in the cited clause. Reject before a second paid read.
            result=self.run_reads(vote)
            self.assertEqual((result.intent,result.reason,result.patch),("clarify","invalid_reading",{}))
        for vote in (self.edit("4",self.packet["text"],"2"),dict(self.latest,intent="estimate")):
            self.assertNotEqual(self.run_reads(vote,self.old).intent,"change")

    def test_one_invalid_read_consumes_the_budget(self):
        answer=self.run_reads({},self.latest,self.old)
        self.assertEqual(answer.intent,"clarify")
        self.assertNotIn("current_check",self.codes)

    def test_terms_need_agreement_and_cannot_change_an_order(self):
        a=dict(intent="aside",ask="terms:1",changes=[])
        b=dict(a,ask="missing:en")
        self.assertEqual(self.run_reads(a,b,a).reference,"terms:1")
        for vote in (self.latest,dict(a,ask="terms:2"),dict(a,intent="consult"),b):
            answer=self.run_reads(a,b,vote)
            self.assertEqual((answer.intent,answer.reference),("consult","missing:ru"))
        self.assertEqual(self.run_reads(a,dict(a,ask="terms:2")).intent,"consult")

