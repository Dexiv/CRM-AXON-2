"""3.2.1–5. Check public replies, actual fields and reply binding over several HTTP turns."""
import json
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Case, Offer, Operation
from .test_api import HOTEL, Lab, command
from .test_model_transport import answer, change, response

KEY = "children_ages"
ASK = answer("clarify",[],KEY)
REFUSE = answer("withheld",[],KEY)


@override_settings(LOCAL=True,AXON_FIXTURES=True,AXON_SIMULATOR=False)
class RefusalFlow(Lab,TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ",AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_MODEL="synthetic",AXON_OPENAI_API_KEY="synthetic"))
        self.http = self.enterContext(patch.object(openai_provider,"_post"))
        config = self.admin.get(HOTEL).json()["config"]
        config["assistant"]["guides"] = {
            KEY:dict(scope="Возраст детей",answers={"ru":"Укажите полные годы."})}
        self.configure(config)
        self.open()

    def case(self):
        return Case.objects.get(conversation_id=self.path.rsplit("/",1)[1])

    def turn(self, text, *readings):
        self.http.reset_mock()
        self.http.side_effect = [response(r) for r in readings]
        event = command("message",text=text)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.http.call_count,len(readings))
        self.assertEqual(result["mode"],"auto")
        return result

    def guide(self):
        guide = answer("consult",[],KEY+"@ru")
        self.turn("Как указывать возраст детей?",guide,guide)

    def test_refusal_retires_only_its_own_question_and_keeps_requirement_open(self):
        # Start with a validated public question, with another detail outstanding.
        dates = answer(changes=[change("check_in","2027-03-05","2027-03-05"),
            change("check_out","2027-03-07","2027-03-07"),change("adults","2","два взрослых")])
        self.turn("С 2027-03-05 по 2027-03-07, два взрослых",dates,dates)
        self.assertEqual(self.case().focus["question"]["key"],KEY)
        self.guide()
        result = self.turn("Не хочу сообщать возраст детей",ASK,REFUSE,REFUSE)
        self.assertNotIn("?",result["reply"])
        self.assertNotIn("question",self.case().focus)
        self.assertEqual(self.case().focus["withheld"]["key"],KEY)
        rooms = answer(changes=[change("rooms","1","один номер")])
        result = self.turn("один номер",rooms,rooms)
        primary = json.loads(json.loads(self.http.call_args_list[0].args[0])["input"])
        self.assertEqual(primary["asked"],[])
        self.assertNotIn("withheld",primary)
        self.assertEqual(result["missing"],[KEY])
        self.assertNotIn("?",result["reply"])
        self.assertNotIn(KEY,self.case().fields)
        self.assertNotIn("withheld",self.case().focus)
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_unrelated_open_question_keeps_original_timestamp(self):
        fact = answer(changes=[change("adults","2","Два взрослых")])
        self.turn("Два взрослых",fact,fact)
        original = self.case().focus["question"]
        self.assertEqual(original["key"],"check_in")
        self.guide()
        self.turn("Возраст сообщать не стану",ASK,REFUSE,REFUSE)
        self.assertEqual(self.case().focus["question"],original)
        self.assertEqual(self.case().fields,{"adults":2})

    def test_misplaced_reference_recovers_from_evidence_without_extra_question(self):
        self.guide()
        text = "Балдар барбайт экен."
        fact = answer("reported",[change(KEY,"none",text)])
        result = self.turn(text,answer("clarify",[],KEY+"@ru"),fact,fact)
        self.assertEqual(self.case().fields,{KEY:"none"})
        self.assertNotIn(KEY,result["missing"])
        self.assertNotEqual(self.case().focus["question"]["key"],KEY)
        self.assertFalse(Offer.objects.exists())
