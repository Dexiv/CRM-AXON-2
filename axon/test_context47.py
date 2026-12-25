"""3.2.1–5. Intent changes, evidence, read-only sources and expiring draft memory."""
from datetime import timedelta
import json
from unittest import TestCase
from unittest.mock import patch

from .core import post_intent as reader, validation_trace
from .test_calendar37 import PACKET
from .test_postdate46 import edit
from . import test_relative46 as dates


class Sources(TestCase):
    def decide(self, text, votes, **kw):
        data=dict(PACKET,text=text,**kw)
        with validation_trace.capture(data) as trace, patch.object(
                reader.model_transport,"_invoke",side_effect=votes) as call:
            result=reader.interpret(data)
        return result,call.call_count,[t["code"] for t in trace]

    def test_terms_ambiguous_only_with_missing_info(self):
        terms=dict(intent="consult",ask="terms:3",changes=[])
        missing=dict(terms,ask="missing:ru")
        result,n,codes=self.decide("Что входит в мои условия?",[missing, terms, terms])
        self.assertEqual((result.reference,n,result.resume,result.patch),("terms:3",3,False,{}))
        self.assertIn("current_verified",codes)
        for last in (missing,dict(terms,ask="total:3"),dict(intent="cancel",ask="3",changes=[])):
            result,n,_=self.decide("А какие условия?",[terms,missing,last])
            self.assertEqual((result.reference,result.intent,n),("missing:ru","consult",3))

    def test_no_revote_on_policies_targets_and_estimates(self):
        terms=dict(intent="consult",ask="terms:3",changes=[])
        for other in ("cancel_terms:ru","total:3"):
            result,n,_=self.decide("Условия?",[terms,dict(terms,ask=other)])
            self.assertEqual((result.reference,n),("missing:ru",2))
        result,n,_=self.decide("Условия?",[terms,dict(terms,ask="missing:ru")],
                                cases=PACKET["cases"]+[dict(PACKET["cases"][0],number=4)])
        self.assertEqual((result.reference,n),("missing:ru",2))
        result,n,_=self.decide("Ещё на день позже?",[edit("+1D","на день позже"),
                                     edit("+1D","на день позже",intent="estimate")])
        self.assertFalse(result.patch)
        self.assertEqual(n,2)

    def test_disjoint_shift_evidence(self):
        result,n,codes=self.decide("На день позже или на день раньше?",
                [edit("+1D","На день позже"),edit("+1D","на день раньше")])
        self.assertEqual((result.intent,n,result.patch),("clarify",2,{}))
        self.assertIn("evidence_mismatch",codes)

    def test_previous_and_current_do_not_agree_on_a_shift(self):
        result,_,_=self.decide("А может, на сутки позже?",
               [edit("+1D","на сутки позже"),edit("+1D","на день раньше")],
               previous="Перенесите на день раньше")
        self.assertFalse(result.patch)

    def test_no_machine_tokens_or_clipped_citations(self):
        for text,cite in (("код +1D","+1D"),("код +1D","код +1D"),("код @D1","код @D1"),
                          ("код +1N","код +1N"),("код +1D","1D"),
                          ("на один день","дин день"),("01.12.2027","01.12.2027")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                reader.parse(edit("+1D",cite),dict(PACKET,text=text))

    def test_one_citation_cannot_supply_a_shift_and_a_day_in_either_order(self):
        phrase="через 1 день"
        vote=edit("@D1",phrase)
        vote["changes"].extend(edit("+1D",phrase,field="finish")["changes"])
        for _ in range(2):
            with self.assertRaises(ValueError):
                reader.parse(vote,dict(PACKET,text=phrase))
            vote["changes"].reverse()

    def test_extension_from_public_boundary_in_any_order(self):
        phrase="Extend for one more day"
        data=dict(PACKET,text=phrase)
        body=json.loads(reader.request(data,"stub",False))
        self.assertIn("ONLY finish with +1D",body["instructions"])
        result,n,_=self.decide(phrase,[edit("+1D",q,field="finish") for q in (phrase,"one more day")])
        self.assertEqual((result.patch,n),({"finish":"2028-03-02"},2))


@dates.override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Memory(dates.Lab, dates.TestCase):
    say=dates.Dates.say
    facts=dates.Dates.facts

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ",AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_MODEL="test-model",AXON_OPENAI_API_KEY="fake"))
        self.api=self.enterContext(patch.object(dates.openai_provider,"_post"))
        cfg=self.admin.get(dates.HOTEL).json()["config"]
        cfg.pop("phrases",None)
        cfg["assistant"]=dict(instructions="Собери данные",field_guidance={},calendar=dates.POLICY,
                              question_order=["children_ages"],
                              questions={"children_ages":"Если будут дети, сколько им лет?"},
                              followup_questions={"children_ages":"Если едут дети, уточните их возраст?"},
                              codes={"children_ages":["none"]})
        self.configure(cfg)
        self.open()
        self.now.return_value=dates.NOW+timedelta(days=1)

    def window(self):
        return dates.Case.objects.get(conversation_id=self.path.rsplit("/",1)[1]).focus.get("date_window")

    def test_pause_after_new_information_does_not_erase_week(self):
        self.say("На следующих выходных",("check_in","@weekend1","На следующих выходных"))
        initial=self.window()
        self.assertIsNotNone(initial)
        self.now.return_value+=timedelta(minutes=10)
        self.say("Двое взрослых",("adults","2","Двое взрослых"))
        self.assertEqual(initial,self.window())
        self.now.return_value+=timedelta(minutes=40)
        reply=self.say("В субботу на две ночи",("check_in","@P6","В субботу"),("check_out","@N2","две ночи"))
        self.assertEqual(reply["reply"],"Тогда с 26.12.2026 по 28.12.2026. Если едут дети, уточните их возраст?")
        self.assertEqual(self.facts(),dict(adults=2,check_in="2026-12-26",check_out="2026-12-28"))
        self.assertIsNone(self.window())

    def test_change_of_mind_replaces_window_only(self):
        self.say("Twin на этих выходных",("category","Twin","Twin"),("check_in","@weekend0","на этих выходных"))
        self.say("Нет, next weekend",("check_in","@weekend1","next weekend"))
        self.assertEqual(self.window()["window"],["2026-12-26","2026-12-27"])
        self.assertEqual(self.facts(),{"category":"Twin"})
        self.assertFalse(dates.Offer.objects.exists())

    def test_interruption_never_renews_a_window(self):
        self.say("На следующих выходных",("check_in","@weekend1","На следующих выходных"))
        self.now.return_value+=timedelta(hours=23)
        self.say("Один номер",("rooms","1","Один номер"))
        self.now.return_value+=timedelta(hours=1)
        self.api.return_value=dates.response(dates.answer(changes=[dates.change("check_in","@P6","В субботу")]))
        self.send(dates.command("message",text="В субботу"))
        self.assertEqual(self.facts(),{"rooms":1})
        packet=json.loads(json.loads(self.api.call_args.args[0])["input"])
        self.assertNotIn("window", packet["calendar"])

    def test_window_expires_while_a_model_reads(self):
        self.say("На следующих выходных",("check_in","@weekend1","На следующих выходных"))
        self.now.return_value+=timedelta(days=1,seconds=-1)
        def respond(*args):
            self.now.return_value+=timedelta(seconds=2)
            return dates.response(dates.answer(changes=[dates.change("check_in","@P6","В субботу")]))
        self.api.side_effect=respond
        result=self.send(dates.command("message",text="В субботу"))
        self.assertEqual(result["mode"],"auto")
        self.assertFalse(self.facts())
        self.assertFalse(dates.Offer.objects.exists())
        self.assertIsNone(self.window())

    def test_followup_cannot_introduce_a_private_or_new_field(self):
        for key,value in (("contact","Куда написать?"),("rooms","Сколько номеров?"),
                          ("children_ages","Если будут дети, сколько им лет?"),
                          ("children_ages","Один? Два?")):
            cfg=self.admin.get(dates.HOTEL).json()["config"]
            cfg["assistant"]["followup_questions"]={key:value}
            with self.assertRaises(ValueError):
                dates.studio.validate("hotel",cfg)

    def test_pause_drops_option_but_preserves_accepted_category(self):
        self.say("Twin на этих выходных",("category","Twin","Twin"),("check_in","@weekend0","на этих выходных"))
        self.api.return_value=dates.response(dates.answer("pause",[]))
        self.send(dates.command("message",text="Я пока передумала"))
        self.assertIsNone(self.window())
        self.assertEqual(self.facts(),{"category":"Twin"})
