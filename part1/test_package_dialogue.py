"""No-package conversation is a scoped read over an unchanged stay, not a booking."""
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from axon.guest_availability import respond,respond_query
NOW=datetime(2026,12,26,10,tzinfo=timezone(timedelta(hours=6)))
Q=dict(arrival="2026-12-29",departure="2027-01-02",guests=4,category="standard_double")
STAMP=NOW.isoformat()
CTX={**Q,"_adults":True}
def fixture(q,policy="mandatory",source="local_demo",capacity=2):
    return {**q,"source":source,"status":"available" if capacity>=q["guests"] else "unavailable","checked_at":STAMP,
            "package_policy":policy,"package_source":"local_demo" if source=="local_demo" else "none",
            "package_reason":{"mandatory":"exclusive_fixture","optional":"regular_permitted"}.get(policy,"not_verified"),
            "categories":[{"code":q["category"],"capacity":capacity,"available_units":1 if capacity>=q["guests"] else 0}],
            "quotes":[],"alternatives":[]}
class PackageDialog(unittest.TestCase):
    def setUp(self):
        self.calls=[];self.policy="mandatory";self.capacity=2
    def offer(self,*,arrival,departure,guests,category,adults_only,nearby,rate_preference="any"):
        q=dict(arrival=arrival,departure=departure,guests=guests,category=category)
        self.calls.append({**q,"adults_only":adults_only,"nearby":nearby,"rate_preference":rate_preference})
        return fixture(q,self.policy,capacity=self.capacity)
    def ask(self,text,ctx=CTX,locale=None):
        return respond(text,today=NOW.date(),now=NOW,lookup=lambda **kw:None,offer=self.offer,context=ctx,locale=locale)
    def test_target_case_no_package_keeps_exact_dates_category_and_party(self):
        for text,locale in (("А если я хочу на эти же даты, но без этого пакета?", "ru"),
                            ("Can I stay without the package?", "en"),
                            ("Пакетсиз болобу?", "ky"),
                            ("Жаңы жылдык пакетсиз бөлмө барбы?", "ky"),
                            ("Обычный тариф", "ru"),
                            ("Можно ли забронировать без пакета?", "ru")):
            with self.subTest(text=text):
                r=self.ask(text,locale=locale)
                self.assertEqual(r["decision"],"unavailable")
                self.assertEqual(r["details"]["package_policy"],"mandatory")
                self.assertEqual(r["details"]["availability_reason"],"capacity")
                self.assertEqual(self.calls[-1],{**Q,"adults_only":True,"nearby":False,"rate_preference":"standard"})
                self.assertEqual(r["details"]["quotes"][0]["options"],[])
                self.assertEqual(r["context"]["_rate"],"standard")
                self.assertIn("2",r["reply"])
                self.assertNotIn("KGS",r["reply"])
    def test_unknown_policy_not_presented_as_mandatory_or_permitted(self):
        self.policy="unknown"
        r=self.ask("без пакета")
        self.assertIn("не подтверждены",r["reply"])
        self.assertEqual(r["details"]["package_policy"],"unknown")
    def test_policy_question_preserves_exact_stay_without_optin_to_rate(self):
        r=self.ask("Обязателен ли пакет?")
        self.assertEqual(r["decision"],"unavailable")
        self.assertTrue(r["package_question"])
        self.assertEqual(self.calls[-1]["rate_preference"],"any")
    def test_missing_scope_keeps_preference_and_asks_not_guesses(self):
        r=self.ask("без пакета",ctx=None)
        self.assertEqual(r["decision"],"clarify")
        self.assertEqual(self.calls,[])
        self.assertEqual(r["context"]["_rate"],"standard")
    def test_new_option_uses_source_and_filters_untrusted_package_rates(self):
        self.policy="optional";self.capacity=4
        def offer(**kw):
            core={k:kw[k] for k in Q}
            raw=fixture(core,"optional",capacity=4)
            raw["quotes"]=[{"category":core["category"],"status":"priced","reason":"priced","source":"local_demo",
               "currency":"KGS","nights":4,"profile_version":2,"checked_at":STAMP,
               "valid_until":(NOW+timedelta(minutes=4)).isoformat(),"options":[{
                   "rate_id":"rate-a","total":"20000.00","currency":"KGS","basis":"nightly","nightly_amount":"5000.00",
                   "night_count":4,"campaign":None,"rate_kind":"package"}]}] # deliberately mislabeled syndicated option
            return raw
        r=respond_query({**Q,"adults_only":True,"rate_preference":"standard"},today=NOW.date(),
               now=NOW,lookup=lambda **kw:None,offer=offer)
        self.assertEqual(r["details"]["quotes"][0]["status"],"unknown")
        self.assertNotIn("20000",r["reply"])
    def test_malformed_package_policy_abstains(self):
        self.policy="unknown"
        r=self.ask("без пакета")
        self.assertEqual(r["details"]["package_source"],"none")

if __name__=="__main__":
    unittest.main()
