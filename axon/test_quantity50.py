"""§§3.2.1–3.2.4. Same wrong quantity from both reads, digit and spoken controls."""
from datetime import date
from functools import partial
import json
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from . import studio
from .core import cardinals, edit_values, model_transport, openai_provider, reasoning
from .models import Case, Offer, Operation
from .test_api import HOTEL, Lab, command
from .test_model_transport import answer, change, response
from .test_relative46 import POLICY


def packet(profile, field, text, facts=None):
    config = studio.template(profile, profile)
    spec = config["profile"]
    context = dict(fields=spec["fields"], private=spec.get("private", []),
                   facts=facts or {}, asked=[field], missing=[field])
    guidance=json.loads((Path(__file__).parent/"examples"/f"{profile}.assistant.json").read_bytes())
    result = reasoning.packet(text, context, guidance, date(2026, 12, 14), {})
    if profile == "hotel":
        result["calendar"] = POLICY
    return result


def read(p, field, value):
    result = answer(changes=[change(field, value, p["text"])])
    with patch.object(model_transport, "_invoke", return_value=result):
        return reasoning.interpret(p, model_transport.propose, priced=True, verify=partial(
            model_transport.review, complete=True, check_coverage=True))


class Reintroduction(SimpleTestCase):
    def test_only_language_can_differ_after_request_for_name(self):
        from .core.addressing import proposal
        p=dict(text="Меня зовут Айбек",addressing="awaiting")
        primary=answer("name_ru", [], "word:3")
        changed=answer("name_ky", [], "word:3")
        agreed=proposal(p,primary,lambda _:changed)
        self.assertEqual(agreed.salutation,("name_ru","word:3"))
        self.assertFalse(agreed.patch)
        for different in (dict(changed,ask="word:2"),dict(changed,changes=[{}]),answer("clarify",[])):
            self.assertEqual(proposal(p,primary,lambda _:different).reason,"address_uncertain")
        self.assertEqual(proposal(p,primary,lambda _:answer("forget_ru",[])).salutation[0],"forget_ru")
        self.assertEqual(proposal(dict(p,addressing="normal"),primary,lambda _:changed).reason,"address_uncertain")


class Quantities(SimpleTestCase):
    def test_an_independent_contradiction_overrides_unanimous_extraction(self):
        for profile, field, text, right, wrong in (
            ("hotel","adults","Трое взрослых","3","2"),
            ("sport","participants","Нас трое","3","2"),
            ("sport","participants","Үч киши","3","2"),
            ("sport","participants","Four of us","4","3"),
            ("hotel","children_ages","Ему шесть.","6","none"),
            ("hotel","children_ages","Ему одиннадцать.","11","6"),
            ("hotel","check_out","три ночи","@N3","@N2"),
        ):
            with self.subTest(text=text):
                p=packet(profile,field,text,{"check_in":"2026-12-15"} if field=="check_out" else {})
                bad=read(p,field,wrong)
                self.assertEqual((bad.intent,bad.patch,bad.ask),("clarify",{},field))
                good=read(p,field,right)
                self.assertEqual(str(good.patch.get(field)),"2026-12-18" if field=="check_out" else right)

    def test_no_inferred_age_from_unknown_answer(self):
        field="children_ages"
        p=packet("hotel",field,"Не знаю.")
        self.assertEqual(read(p,field,"6").reason,"disputed_field")
        p=packet("hotel",field,"Без детей")
        self.assertEqual(read(p,field,"none").patch,{field:"none"})

    def test_grammar_does_not_choose_fields_and_handles_boundaries(self):
        self.assertTrue(cardinals.compatible("twenty-one",21))
        self.assertFalse(cardinals.compatible("twenty-one",1))
        self.assertTrue(cardinals.compatible("ТРЁХ",3))
        self.assertEqual(cardinals.magnitudes("трогать stone"),[])
        self.assertFalse(cardinals.compatible("two or three",2))
        self.assertFalse(cardinals.compatible("two or three",3))

    def test_edit_and_shift_magnitudes_need_consistent_evidence(self):
        for text in ("добавьте три места", "move by three days", "үч күн"):
            with self.subTest(text=text):
                p=dict(text=text,previous="",selected=None,cases=[])
                edit_values.validate_operand(p,text,3,delta=True)
                with self.assertRaisesRegex(ValueError,"numeric_conflict"):
                    edit_values.validate_operand(p,text,2,delta=True)


@override_settings(AXON_FIXTURES=True,AXON_SIMULATOR=False)
class Guests(Lab,TestCase):
    def test_misread_cannot_select_cheaper_rate_then_recover_in_same_chat(self):
        self.enterContext(patch.dict("os.environ",AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_MODEL="test-model",AXON_OPENAI_API_KEY="fake"))
        cfg=self.admin.get(HOTEL).json()["config"]
        cfg.pop("phrases",None)
        cfg["assistant"]=json.loads((Path(__file__).parent/"examples/hotel.assistant.json").read_bytes())
        cfg["catalog"]["group"]=dict(cfg["catalog"]["rate-a"],adults=3,nightly="7600.00",terms="за ночь")
        cfg["policy"]["regular_rates"].append("group")
        self.configure(cfg)
        self.open()
        case_id=self.guest.get(self.path).json()["case_id"]
        facts=dict(rooms=1,check_in="2027-01-30",check_out="2027-02-01",category="Twin",children_ages="none")
        self.send(command("quote",fields=facts))
        event=command("message",text="Трое взрослых")
        with patch.object(openai_provider,"_post") as api:
            api.return_value=response(answer(changes=[change("adults","2",event["text"])]))
            first=self.send(event)
            self.assertEqual(first["mode"],"auto")
            self.assertFalse(first.get("offer"))
            self.assertEqual(Case.objects.get(pk=case_id).fields,facts)
            self.assertTrue(self.send(event)["duplicate"])
            self.assertFalse(Offer.objects.exists())
            api.return_value=response(answer(changes=[change("adults","3","3")]))
            fixed=self.send(command("message",text="3"))
            self.assertEqual(fixed["offer"]["rate_id"],"group")
            self.assertEqual(fixed["offer"]["total"],"15200.00")
            self.assertEqual(Case.objects.get(pk=case_id).fields,facts|{"adults":3})
            self.assertFalse(Operation.objects.exists())
