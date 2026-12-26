"""Exact holiday case: source-scoped package policy does not hide occupancy."""
from datetime import datetime, timezone as utc
import os
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from . import inventory, quote_policy, stay_options, studio
from .models import Case, Membership, Offer, Operation, Organization, Profile


NOW=datetime(2026,12,26,7,tzinfo=utc.utc)
ARRIVAL,DEPARTURE="2026-12-29","2027-01-02"


@override_settings(LOCAL=True,AXON_FIXTURES=True)
class PackageScope(TestCase):
    def setUp(self):
        self.enterContext(patch.object(timezone,"now",return_value=NOW))
        self.enterContext(patch.dict(os.environ, LAB_WEB_ONLY="1"))
        self.org=Organization.objects.create(slug="nomad-lab",name="Demo")
        self.admin=Membership.objects.create(tenant=self.org,role="admin",
                    user=get_user_model().objects.create_user("demo-admin"))
        studio.change(self.org,self.admin,"hotel",{"action":"create","revision":0,"template":"hotel"})
        studio.change(self.org,self.admin,"hotel",{"action":"publish","revision":1})
        inventory.seed_local_inventory(self.org)
        self.guest=Client()

    def query(self,guests,category,**kw):
        return stay_options.evaluate(self.org,arrival=ARRIVAL,departure=DEPARTURE,guests=guests,
                                     category=category,adults_only=True,**kw)

    def quote(self,adults,category,rate_id=None):
        opened=self.guest.post("/api/nomad-lab/chats",{"profile":"hotel"},content_type="application/json").json()
        self.opened=opened
        values={"adults":adults,"children_ages":"none","rooms":1,
                "check_in":ARRIVAL,"check_out":DEPARTURE,"category":category}
        data={"action":"quote","fields":values,"event_id":str(uuid4())}
        if rate_id:
            data["rate_id"]=rate_id
        response=self.guest.post("/api/nomad-lab/chats/"+opened["id"],data,content_type="application/json",
                                 HTTP_X_CHAT_TOKEN=opened["token"])
        self.assertEqual(response.status_code,200,response.content)
        return response.json()

    def optional(self):
        obj=Profile.objects.get(tenant=self.org,code="hotel")
        config=obj.active.config
        config["policy"]["campaigns"][0]["mode"]="parallel"
        draft=studio.change(self.org,self.admin,"hotel",{"action":"save","revision":obj.draft_revision,"config":config})
        studio.change(self.org,self.admin,"hotel",{"action":"publish","revision":draft.draft_revision})

    def test_exact_reported_double_capacity_even_when_demo_policy_exclusive(self):
        read=self.query(4,"standard_double")
        self.assertEqual((read["status"],read["reason"]),("unavailable","capacity"))
        self.assertEqual(read["package_policy"],"mandatory")
        self.assertEqual(read["package_source"],"local_demo")
        self.assertTrue(any(a["category"]=="family" and a["arrival"]==ARRIVAL and a["departure"]==DEPARTURE
                            and a["guests"]==4 and a["quote"]["status"]=="unknown" for a in read["alternatives"]))
        q=self.quote(4,"Double")
        self.assertEqual(q["reason"],"capacity_mismatch")
        self.assertEqual((q["capacity_max"],q["guests"],q["requested_category"]),(2,4,"standard_double"))
        self.assertEqual([a["code"] for a in q["same_stay_alternatives"]],["family"])
        self.assertNotIn("offer",q)
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    def test_mandatory_does_not_fall_back_to_regular_for_same_dates(self):
        r=self.query(2,"standard_twin",rate_preference="standard")
        self.assertEqual((r["status"],r["package_policy"]),("available","mandatory"))
        self.assertEqual(r["quotes"][0]["reason"],"mandatory_package")
        q=self.quote(2,"Twin","rate-a")
        self.assertEqual(q["reason"],"package_dates")
        self.assertNotIn("offer",q)
        self.assertFalse(Offer.objects.exists())

    def test_optional_published_fixture_allows_same_date_verified_standard(self):
        self.optional()
        r=self.query(2,"standard_twin",rate_preference="standard")
        self.assertEqual((r["status"],r["package_policy"],r["package_source"]),("available","optional","local_demo"))
        self.assertEqual([(o["rate_id"],o["rate_kind"],o["total"]) for o in r["quotes"][0]["options"]],
                         [("rate-a","standard","20000.00")])
        actual=self.quote(2,"Twin","rate-a")
        self.assertEqual(actual["offer"]["total"],"20000.00")
        self.assertEqual(actual["package_policy"],"optional")
        self.assertFalse(Operation.objects.exists())

    def test_guarded_offer_rechecked_even_if_interactive_mode_removed(self):
        self.optional()
        reply=self.quote(2,"Twin","rate-a")
        offer=Offer.objects.get(pk=reply["offer"]["id"])
        self.assertEqual(offer.evidence["inventory_scope"],"local_demo")
        inventory.change(self.org,self.admin,{"action":"hold","arrival":ARRIVAL,"departure":DEPARTURE,
                         "guests":2,"category":"standard_twin","request_id":str(uuid4())})
        # The only continuously free Twin was held after the observation.
        self.assertEqual(self.query(2,"standard_twin")["status"],"unavailable")
        with patch.dict(os.environ, LAB_WEB_ONLY="0",LAB_NO_INTEGRATIONS="0"):
            response=self.guest.post("/api/nomad-lab/chats/"+self.opened["id"],
                       {"action":"accept","offer_id":str(offer.pk),"fields":{"contact":"test@example.invalid"},
                        "event_id":str(uuid4())},content_type="application/json",HTTP_X_CHAT_TOKEN=self.opened["token"])
        self.assertEqual(response.status_code,409,response.content)
        self.assertFalse(Operation.objects.exists())

    def test_interactive_missing_ledger_never_falls_back_to_fixture(self):
        from .models import InventoryHold, InventoryUnit, InventoryLedger
        InventoryHold.objects.filter(tenant=self.org).delete()
        InventoryUnit.objects.filter(tenant=self.org).delete()
        InventoryLedger.objects.filter(tenant=self.org).delete()
        self.optional()
        q=self.quote(2,"Twin","rate-a")
        self.assertEqual(q["reason"],"source_unavailable")
        self.assertEqual(q["package_policy"],"unknown")
        self.assertFalse(Offer.objects.exists() or Operation.objects.exists())

    @override_settings(AXON_GUEST_AVAILABILITY=True)
    def test_standard_intent_survives_quote_and_does_not_switch_to_package(self):
        opened=self.guest.post("/api/nomad-lab/chats",{"profile":"hotel"},content_type="application/json").json()
        path="/api/nomad-lab/chats/"+opened["id"]
        def send(action,**args):
            response=self.guest.post(path,{"action":action,"event_id":str(uuid4()),**args},
                     content_type="application/json",HTTP_X_CHAT_TOKEN=opened["token"])
            self.assertEqual(response.status_code,200,response.content)
            return response.json()
        fields={"adults":2,"children_ages":"none","rooms":1,"check_in":"2026-12-31","check_out":"2027-01-02","category":"Twin"}
        # In the published mandatory synthetic fixture these exact dates permit
        # the package, but the visitor explicitly excludes that product.
        msg=send("message",text="Есть ли Standard Twin с 2026-12-31 по 2027-01-02 для 2 взрослых без пакета?")
        case=Case.objects.get(pk=opened["case_id"])
        self.assertEqual(case.focus.get("stay_rate_preference",{}).get("value"),"standard",msg)
        for extra in ({},{"rate_id":"ny-package"},{"rate_id":"rate-a"},{}):
            result=send("quote",fields=fields,**extra)
            self.assertEqual(result["rate_preference"],"standard")
            self.assertEqual(result["reason"],"mandatory_package")
            self.assertNotIn("offer",result)
            case.refresh_from_db()
            self.assertEqual(case.focus.get("stay_rate_preference",{}).get("value"),"standard")
        self.assertFalse(Offer.objects.exists())
        send("message",text="Любой тариф подходит")
        case.refresh_from_db()
        self.assertNotIn("stay_rate_preference",case.focus)
        ok=send("quote",fields=fields,rate_id="ny-package")
        self.assertEqual(ok["offer"]["rate_id"],"ny-package")
        changed=send("message",text="Без пакета, пожалуйста")
        case.refresh_from_db()
        self.assertEqual(case.focus.get("stay_rate_preference",{}).get("value"),"standard",changed)
        response=self.guest.post(path,{"action":"accept","offer_id":ok["offer"]["id"],
                      "fields":{"contact":"test@example.invalid"},"event_id":str(uuid4())},
                      content_type="application/json",HTTP_X_CHAT_TOKEN=opened["token"])
        self.assertEqual(response.status_code,409,response.content)
        self.assertFalse(Operation.objects.exists())

    def test_overlap_half_open_and_real_or_unknown_policy(self):
        obj=Profile.objects.get(tenant=self.org,code="hotel")
        policy=obj.active.config["policy"]
        for a,b in (("2026-12-29","2026-12-31"),("2027-01-04","2027-01-05")):
            self.assertEqual(quote_policy.describe(policy,a,b,local=True)["package_policy"],"optional")
        self.assertEqual(quote_policy.describe(policy,ARRIVAL,DEPARTURE,local=False)["package_policy"],"unknown")
        with override_settings(LOCAL=False,AXON_FIXTURES=False):
            r=self.query(2,"standard_twin",rate_preference="standard")
            self.assertEqual((r["package_policy"],r["package_source"],r["quotes"][0]["options"]),
                             ("unknown","none",[]))

