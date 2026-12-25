"""§3.2.1–4 and §3.2.6. Synthetic relative dates, real domain, no external API."""
import json
from datetime import date,timedelta
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase,override_settings

from . import studio
from .core import relative,openai_provider
from .models import Case,Offer,Operation
from .test_api import Lab,HOTEL,NOW,command
from .test_model_transport import response,answer,change

POLICY=json.loads((Path(__file__).parent/"examples/calendar46.json").read_bytes())


@override_settings(AXON_FIXTURES=True,AXON_SIMULATOR=False)
class Dates(Lab,TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ",AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_MODEL="test-model",AXON_OPENAI_API_KEY="fake"))
        self.api=self.enterContext(patch.object(openai_provider,"_post"))
        cfg=self.admin.get(HOTEL).json()["config"]
        cfg.pop("phrases",None)
        cfg["assistant"]=dict(instructions="Собери данные",field_guidance={},calendar=POLICY,
                              codes={"children_ages":["none"]})
        self.configure(cfg)
        self.open()
        self.now.return_value=NOW+timedelta(days=1)

    def say(self,text,*readings):
        msg=command("message",text=text)
        self.api.return_value=response(answer(changes=[change(*v) for v in readings]))
        result=self.send(msg)
        self.assertEqual(result["mode"],"auto",self.admin.get(self.path).json()["changes"][:1])
        calls=self.api.call_count
        self.assertTrue(self.send(msg)["duplicate"])
        self.assertEqual(self.api.call_count,calls)
        return result

    def facts(self):
        return self.guest.get(self.path).json()["fields"]

    def test_tomorrow_and_duration(self):
        self.say("Завтра на две ночи",("check_in","@D1","Завтра"),("check_out","@N2","две ночи"))
        self.assertEqual(self.facts(),dict(check_in="2026-12-15",check_out="2026-12-17"))
        self.assertEqual(self.api.call_count,2)
        self.assertFalse(Operation.objects.exists())

    def test_window_followed_by_weekday(self):
        result=self.say("Один Twin на этих выходных",("rooms","1","Один"),("category","Twin","Twin"),
                        ("check_in","@weekend0","на этих выходных"))
        self.assertIn("19.12.2026",result["reply"])
        self.assertEqual(self.facts(),dict(category="Twin",rooms=1))
        self.assertFalse(Offer.objects.exists())
        self.now.return_value+=timedelta(hours=2)
        self.say("В субботу, на одну ночь",("check_in","@P6","В субботу"),("check_out","@N1","одну ночь"))
        self.assertEqual(self.facts(),dict(category="Twin",rooms=1,check_in="2026-12-19",check_out="2026-12-20"))

    def test_campaign_is_not_an_offer(self):
        result=self.say("Видел на сайте новогодний пакет",("check_in","@event.new_year","новогодний пакет"))
        self.assertIn("31.12.2026",result["reply"])
        self.assertIn("1, 2 или 4",result["reply"])
        self.assertNotIn("KGS",result["reply"])
        self.assertFalse(self.facts())
        self.assertFalse(Offer.objects.exists())
        self.assertNotIn("retreat",str(self.api.call_args_list))
        self.say("Давайте на две ночи",("check_out","@N2","две ночи"))
        self.assertEqual(self.facts(),{"check_in":"2026-12-31","check_out":"2027-01-02"})
        self.assertFalse(Offer.objects.exists())
        result=self.say("Один Twin, двое взрослых без детей",("rooms","1","Один"),("category","Twin","Twin"),
                        ("adults","2","двое взрослых"),("children_ages","none","без детей"))
        self.assertEqual(result["offer"]["rate_id"],"ny-package")
        self.assertEqual(result["offer"]["total"],"20000.00")
        self.assertFalse(Operation.objects.exists())

    def test_event_restrictions(self):
        cfg=self.admin.get(HOTEL).json()["config"]
        for key in ("retreat","not_found"):
            cfg["assistant"]["calendar"]["events"]={key:"Программа"}
            with self.assertRaises(ValueError):
                studio.validate("hotel",cfg)
        cfg["assistant"]["calendar"]=dict(POLICY,start="check_out",end="check_in")
        with self.assertRaises(ValueError):
            studio.validate("hotel",cfg)

    def test_day_changes_while_interpreting(self):
        self.now.return_value=NOW.replace(hour=17,minute=59,second=58)
        def send(*args):
            self.now.return_value=NOW.replace(hour=18,minute=0,second=1)
            return response(answer(changes=[change("check_in","@D1","Завтра")]))
        self.api.side_effect=send
        self.say("Завтра")
        self.assertEqual(self.facts(),{"check_in":"2026-12-14"})

    def test_disagreement_cannot_create_dates(self):
        self.api.side_effect=[response(answer(changes=[change("check_in",v,"Завтра")])) for v in ("@D1","@D2")]
        self.send(command("message",text="Завтра"))
        self.assertFalse(self.facts())
        self.assertFalse(Offer.objects.exists())

    def test_vacation_is_not_a_fixed_calendar(self):
        self.say("Хотим на каникулах",("check_in","@open","на каникулах"))
        self.assertFalse(self.facts())
        self.assertFalse(Offer.objects.exists())

    def test_duration_can_follow_a_saved_start_after_a_pause(self):
        self.say("Завтра заедем",("check_in","@D1","Завтра"))
        self.now.return_value+=timedelta(minutes=45)
        self.say("На 2 ночи",("check_out","@N2","2 ночи"))
        self.assertEqual(self.facts(),dict(check_in="2026-12-15",check_out="2026-12-17"))
        self.assertFalse(self.guest.get(self.path).json().get("recheck"))

    def test_clipped_and_replayed_expressions_are_not_evidence(self):
        for text,fragment,token in (("послезавтра","завтра","@D1"),("код @D1","D1","@D1"),
                ("через 1,5 дня","5 дня","@D5"),("слот №3 дня","3 дня","@D3"),
                ("на той неделе","на той неделе","@P2")):
            left=text.index(fragment)
            with self.assertRaises(ValueError):
                relative.parse(dict(calendar=POLICY,today="2026-12-14",text=text),{"check_in":token},
                               {"check_in":(left,left+len(fragment))})

    def test_one_fragment_never_supplies_two_relative_dates(self):
        from .core.reasoning import checked
        for text in ("Завтра","2 января"):
            data=dict(calendar=POLICY,today="2026-12-14",text=text,asked=[],missing=[],facts={},
                      fields=[dict(type="date",id=k) for k in ("check_in","check_out")])
            with self.assertRaises(ValueError):
                checked(data,answer(changes=[change("check_in","@D2",text),
                                             change("check_out","@N2",text)]),1)
        with self.assertRaises(ValueError):
            checked(dict(data,text="Завтра, нет 08.01.2027"),
                    answer(changes=[change("check_in","@D1","Завтра")]),1)
        with self.assertRaises(ValueError):
            checked(dict(data,text="Завтра на две ночи, нет лучше через 5 дней"),
                    answer(changes=[change("check_in","@D1","Завтра"),change("check_out","@N2","две ночи")]),1)

    def test_window_and_week_agree_only_on_the_same_day(self):
        for alternative,agree in (("@W0.6",True),("@W1.6",False)):
            self.open()
            self.api.side_effect=None
            self.say("На этих выходных",("check_in","@weekend0","На этих выходных"))
            self.api.side_effect=[response(answer(changes=[change("check_in",token,"в субботу"),
                                change("check_out","@N2","две ночи")])) for token in ("@P6",alternative)]
            self.send(command("message",text="Заедем в субботу на две ночи"))
            self.assertEqual(self.facts(),({"check_in":"2026-12-19","check_out":"2026-12-21"} if agree else {}))

    def test_stale_option_cannot_supply_an_arrival(self):
        self.say("Новогодний пакет",("check_in","@event.new_year","Новогодний пакет"))
        self.now.return_value+=timedelta(minutes=16)
        self.api.return_value=response(answer(changes=[change("check_out","@N2","две ночи")]))
        self.send(command("message",text="Давайте на две ночи"))
        self.assertFalse(self.facts())
        self.assertNotIn('"package"',json.loads(self.api.call_args.args[0])["input"])

    def test_same_words_different_weekend_after_pause(self):
        for token,day in (("@weekend0","2026-12-19"),("@weekend1","2026-12-26")):
            self.open()
            self.say("На выходных",("check_in",token,"На выходных"))
            self.now.return_value+=timedelta(minutes=40)
            self.say("В субботу",("check_in","@P6","В субботу"))
            self.assertEqual(self.facts(),dict(check_in=day))

    def test_two_wrong_weekday_readings_cannot_escape_window(self):
        self.say("На следующих выходных",("check_in","@weekend1","На следующих выходных"))
        self.api.return_value=response(answer(changes=[change("check_in","@W0.6","В субботу")]))
        self.send(command("message",text="В субботу"))
        self.assertFalse(self.facts())

    def test_bare_package_duration_only_for_delivered_options(self):
        self.say("Новогодний пакет",("check_in","@event.new_year","Новогодний пакет"))
        self.say("2",("check_out","@N2","2"))
        self.assertEqual(self.facts(),{"check_in":"2026-12-31","check_out":"2027-01-02"})
        self.assertFalse(Offer.objects.exists())
        for number,asked in (("2",[]),("3",["check_out"])):
            with self.assertRaises(ValueError):
                relative.parse(dict(calendar=dict(POLICY,package={"from":"2026-12-31","nights":[1,2,4]}),
                        today="2026-12-14",facts={},text=number,asked=asked),
                        {"check_out":"@N"+number},{"check_out":(0,1)})

    def test_wrong_offset_and_missed_duration_correction(self):
        for text,part,key,value in (("На 2 января","На 2 января","check_in","@D2"),
                                  ("Не на две ночи, на четыре","две ночи","check_out","@N2")):
            with self.assertRaises(ValueError):
                relative.parse(dict(calendar=POLICY,today="2026-12-14",facts={"check_in":"2026-12-19"},text=text),
                               {key:value},{key:(text.index(part),text.index(part)+len(part))})

    def test_window_instead_of_package_can_be_a_supplement(self):
        self.say("Новогодний пакет",("check_in","@event.new_year","Новогодний пакет"))
        text="А на этих выходных? Хотим Twin."
        data=[change("check_in","@weekend0","на этих выходных"),change("category","Twin","Twin")]
        self.api.side_effect=[response(dict(answer(changes=data),intent=i)) for i in ("update","supplement")]
        result=self.send(command("message",text=text))
        self.assertIn("19.12.2026",result["reply"])
        self.assertEqual(self.facts(),dict(category="Twin"))

    def test_local_calendar_limits(self):
        with self.assertRaises(ValueError):
            relative.parse(dict(calendar=POLICY,today="2026-12-14",text="две ночи",facts={"check_in":"9999-12-31"}),
                           {"check_out":"@N2"},{"check_out":(0,8)})
        self.assertEqual(relative.exact("@D1",date(2026,12,31)),date(2027,1,1))
        self.assertEqual(relative.exact("@Y1",date(2026,12,31)),date(2027,12,31))
        self.assertEqual(relative.interval("@week1",date(2026,12,27),[6,7]),(date(2026,12,28),date(2027,1,3)))
        self.assertEqual(relative.interval("@weekend0",date(2026,12,14),[5,6]),(date(2026,12,18),date(2026,12,19)))
        for token in ("@D366","@D-2","@D0x","@Y1"):
            with self.assertRaises(ValueError):
                relative.exact(token,date(2028,2,29))
