"""Deterministic production router contract, never calls a real model or supplier."""
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from axon.guest_availability import respond,respond_query

NOW=datetime(2027,1,10,10,0,tzinfo=timezone(timedelta(hours=6)))
Q=dict(arrival="2027-01-14",departure="2027-01-17",guests=2,category="standard_twin")
STAMP=NOW.isoformat()
def quote(code="standard_twin",nights=3,total="15000.00"):
    return {"category":code,"status":"priced","source":"local_demo","currency":"KGS","nights":nights,"options":[
        {"rate_id":"rate-a","total":total,"currency":"KGS","basis":"nightly","nightly_amount":"5000.00",
         "night_count":nights,"campaign":None}],"profile_version":2,"checked_at":STAMP,
         "valid_until":(NOW+timedelta(minutes=5)).isoformat()}

class Concierge(unittest.TestCase):
    def setUp(self):
        self.patch={};self.calls=[]
    def offer(self,*,arrival,departure,guests,category,adults_only,nearby):
        q=dict(arrival=arrival,departure=departure,guests=guests,category=category)
        self.calls.append({**q,"adults_only":adults_only,"nearby":nearby})
        return {**q,"source":"local_demo","status":"available","checked_at":STAMP,
                "categories":[{"code":category or "standard_twin","capacity":2,"available_units":1}],
                "quotes":[quote(category or "standard_twin")],"alternatives":[],**self.patch}
    def query(self,query=Q,locale="ru"):
        return respond_query(query,today=NOW.date(),now=NOW,lookup=lambda **kw:None,offer=self.offer,locale=locale)
    def say(self,text,context=None,locale=None):
        return respond(text,today=NOW.date(),now=NOW,lookup=lambda **kw:None,offer=self.offer,context=context,locale=locale)
    def test_prices_explicit_adults_only(self):
        r=self.query()
        self.assertEqual(r["decision"],"available")
        self.assertEqual(r["details"]["quotes"][0]["status"],"unknown")
        self.assertNotIn("15000",r["reply"])
        self.assertFalse(self.calls[-1]["adults_only"])
        for locale in ("ru","ky","en"):
            r=self.query({**Q,"adults_only":True},locale)
            self.assertEqual(r["details"]["quotes"][0]["options"][0]["total"],"15000.00")
            self.assertIn("15000.00 KGS",r["reply"])
    def test_bad_amount_or_expired_is_never_presented(self):
        for data in (quote(total="9999.00"),{**quote(),"valid_until":NOW.isoformat()},
                     {**quote(),"source":"pms_snapshot"}, {**quote(),"profile_version":True}):
            self.patch["quotes"]=[data]
            r=self.query({**Q,"adults_only":True})
            self.assertEqual(r["details"]["quotes"][0]["status"],"unknown")
            self.assertNotIn("15000",r["reply"])
    def test_explicit_alternatives_only(self):
        a=dict(kind="dates",category=Q["category"],arrival="2027-01-15",departure="2027-01-18",guests=2,available_units=1,
               source="local_demo",checked_at=STAMP,quote=quote())
        b=dict(a,kind="category",category="comfort",arrival=Q["arrival"],departure=Q["departure"],quote=quote("comfort"))
        self.patch={"status":"unavailable","categories":[{"code":Q["category"],"capacity":2,"available_units":0}],
                    "quotes":[],"alternatives":[a,b,{**a,"arrival":"2027-01-12","departure":"2027-01-18"}]}
        r=self.query({**Q,"adults_only":True})
        self.assertEqual([i["kind"] for i in r["details"]["alternatives"]],["category"])
        r=self.query({**Q,"adults_only":True,"nearby":True})
        self.assertEqual([i["kind"] for i in r["details"]["alternatives"]],["dates","category"])
    def test_no_alternatives_on_unknown(self):
        self.patch={"status":"unknown","source":"none","alternatives":[{"kind":"dates"}]}
        self.assertNotIn("details",self.query({**Q,"nearby":True}))
    def test_form_validation(self):
        for q in (dict(Q,guests=True),dict(Q,adults_only="true"),dict(Q,nearby=1),dict(Q,category="Unknown"),
                  dict(Q,arrival="2027-01-09"),dict(Q,departure=Q["arrival"]),dict(Q,tenant="x")):
            self.assertRaises(ValueError,self.query,q)
        self.assertFalse(self.calls)
    def test_followup_adult_confirmation_uses_fresh_evidence(self):
        s="Есть ли Standard Twin с 2027-01-14 по 2027-01-17 для 2 гостей?"
        r=self.say(s)
        self.assertEqual(r["decision"],"available")
        a=self.say("Все взрослые",r["context"])
        self.assertEqual(a["details"]["quotes"][0]["status"],"priced")
        self.assertEqual(len(self.calls),2)
    def test_web_only_obvious_opening_is_not_a_booking_or_unverified_offer(self):
        from axon.guest_availability import ordinary_opening
        for text,locale,adults in (
            ("Здравствуйте, хочу номер на двоих","ru",False),
            ("Hello, I need a room for 2 adults","en",True),
            ("Саламатсызбы, эки чоң кишиге бөлмө керек.","ky",True)):
            with self.subTest(text=text):
                r=ordinary_opening(text,NOW.date())
                self.assertEqual(r["decision"],"clarify")
                self.assertEqual(r["missing"],["arrival","departure"])
                self.assertEqual(r["context"]["guests"],2)
                self.assertEqual(r["context"]["_locale"],locale)
                self.assertEqual(r["context"]["_adults"],adults)
                self.assertNotIn("details",r)
        for text in ("Хочу номер на 2 взрослых с ребёнком", "Что входит в завтрак?", "Хочу номер завтра", "I want two rooms"):
            self.assertIsNone(ordinary_opening(text,NOW.date()))

    def test_price_requests_do_not_fall_back_to_model(self):
        for text in (
            "Сколько стоит Standard Twin с 2027-01-14 по 2027-01-17 для 2 взрослых?",
            "Price for Standard Twin from 2027-01-14 to 2027-01-17 for 2 adults?"):
            r=self.say(text)
            self.assertEqual(r["decision"],"available")
            self.assertTrue(self.calls[-1]["adults_only"])
            self.assertEqual(r["details"]["quotes"][0]["status"],"priced")
    def test_user_provided_number_is_not_price_evidence(self):
        r=self.say("Сколько стоит Standard Twin с 2027-01-14 по 2027-01-17 для 2 взрослых? 5 сом")
        self.assertEqual(r["decision"],"clarify")
        self.assertFalse(self.calls)

if __name__=="__main__":
    unittest.main()
