"""Real PostgreSQL reads and existing synthetic published rate policy."""
from datetime import datetime,timedelta,timezone as utc
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from . import inventory, stay_options, studio
from .models import Audit, InventoryHold, Offer, Operation, Profile
from .test_inventory import Fixture


@override_settings(LOCAL=True, AXON_FIXTURES=True)
class StayOptions(Fixture,TestCase):
    def setUp(self):
        super().setUp()
        studio.change(self.org,self.admin,"hotel",{"action":"create","revision":0,"template":"hotel"})
        studio.change(self.org,self.admin,"hotel",{"action":"publish","revision":1})

    def call_options(self,a=0,b=1,category="standard_twin",guests=2,**kw):
        return stay_options.evaluate(self.org,arrival=self.iso(a),departure=self.iso(b),
                                     guests=guests,category=category,**kw)

    def test_estimate_requires_adults_and_actual_available_unit(self):
        result=self.call_options()
        self.assertEqual(result["quotes"][0]["reason"],"composition_unknown")
        known=self.call_options(adults_only=True)
        quote=known["quotes"][0]
        self.assertEqual(quote["status"],"priced")
        self.assertEqual(quote["options"][0]["total"],"5000.00")
        self.assertEqual(quote["options"][0]["nightly_amount"],"5000.00")
        self.assertEqual(quote["options"][0]["night_count"],1)
        self.assertEqual(quote["profile_version"],1)
        self.assertEqual(quote["options"][0]["currency"],"KGS")
        self.assertLessEqual(datetime.fromisoformat(quote["valid_until"])-timezone.now(),timedelta(minutes=5))
        self.assertEqual(self.call_options(0,5,adults_only=True)["quotes"][0]["status"],"unavailable")

    def test_unpriced_category_and_missing_composition_never_borrow_twin(self):
        q=self.call_options(category="comfort",adults_only=True)["quotes"][0]
        self.assertEqual((q["status"],q["options"]),("unknown",[]))
        q=self.call_options(guests=1,adults_only=True)["quotes"][0]
        self.assertEqual((q["status"],q["options"]),("unknown",[]))

    def test_exact_alt_and_nearby_require_positive_source_and_keep_stay(self):
        counts=(InventoryHold.objects.count(),Audit.objects.count(),Offer.objects.count(),Operation.objects.count())
        exact=self.call_options(1,5)
        self.assertEqual(exact["status"],"unavailable")
        self.assertTrue(exact["alternatives"])
        for alt in exact["alternatives"]:
            self.assertEqual(alt["kind"],"category")
            self.assertEqual((alt["arrival"],alt["departure"],alt["guests"]),(self.iso(1),self.iso(5),2))
            self.assertNotEqual(alt["category"],"standard_twin")
            self.assertGreater(alt["available_units"],0)
        nearby=self.call_options(1,5,nearby=True,adults_only=True)
        self.assertLessEqual(len(nearby["alternatives"]),stay_options.MAX_ALTERNATIVES)
        shifted=[a for a in nearby["alternatives"] if a["kind"]=="dates"]
        self.assertTrue(shifted)
        for alt in shifted:
            self.assertEqual(alt["category"],"standard_twin")
            self.assertEqual((date_delta(alt["arrival"],alt["departure"]),alt["guests"]),(4,2))
            self.assertLessEqual(abs(date_delta(self.iso(1),alt["arrival"])),3)
        self.assertEqual(counts,(InventoryHold.objects.count(),Audit.objects.count(),Offer.objects.count(),Operation.objects.count()))

    def test_unknown_source_and_foreign_pinned_version_not_priced(self):
        active=Profile.objects.get(tenant=self.org,code="hotel").active
        studio.change(self.other,self.outsider,"hotel",{"action":"create","revision":0,"template":"hotel"})
        studio.change(self.other,self.outsider,"hotel",{"action":"publish","revision":1})
        other=Profile.objects.get(tenant=self.other,code="hotel").active
        self.assertEqual(self.call_options(adults_only=True,version=active)["quotes"][0]["status"],"priced")
        self.assertEqual(self.call_options(adults_only=True,version=other)["quotes"][0]["reason"],"profile_changed")
        r=stay_options.evaluate(self.other,arrival=self.iso(0),departure=self.iso(1),
                                guests=2,category="standard_twin",adults_only=True,nearby=True)
        self.assertEqual((r["status"],r["alternatives"],r["quotes"][0]["status"]),("unknown",[],"unknown"))
        r=self.call_options(179,181,nearby=True,adults_only=True)
        self.assertEqual((r["status"],r["alternatives"],r["quotes"][0]["status"]),("unknown",[],"unknown"))

    def test_published_rate_change_and_multiple_public_options(self):
        from copy import deepcopy
        obj=Profile.objects.get(tenant=self.org,code="hotel")
        prior=obj.active
        config=deepcopy(prior.config)
        config["catalog"]["second-public"]={**config["catalog"]["rate-a"],"nightly":"6000.00"}
        config["policy"]["regular_rates"].append("second-public")
        draft=studio.change(self.org,self.admin,"hotel",{"action":"save","revision":obj.draft_revision,"config":config})
        studio.change(self.org,self.admin,"hotel",{"action":"publish","revision":draft.draft_revision})
        new=self.call_options(adults_only=True)["quotes"][0]
        self.assertEqual([row["total"] for row in new["options"]],["5000.00","6000.00"])
        self.assertEqual(new["profile_version"],2)
        old=self.call_options(adults_only=True,version=prior)["quotes"][0]
        self.assertEqual((old["status"],old["reason"]),("unknown","profile_changed"))

    def test_closed_rate_does_not_erase_room_availability_and_package_not_nightly(self):
        # A synthetic date-specific catalog package. Reuse the actual hotel policy.
        now=datetime(2026,12,26,5,tzinfo=utc.utc)
        self.clock.return_value=now
        # Start a fresh independent fixture for these historical price windows. The
        # initial physical-unit ledger was pinned to the 2030 fixture day.
        from .models import InventoryLedger
        # Shift just its known horizon; fixture's old positive busy intervals don't affect these dates.
        InventoryLedger.objects.filter(tenant=self.org).update(start=now.date(),end=now.date()+timedelta(days=180))
        quote=stay_options.evaluate(self.org,arrival="2026-12-31",departure="2027-01-02",
                                    guests=2,category="standard_twin",adults_only=True)["quotes"][0]
        self.assertEqual([(o["total"],o["basis"],o["nightly_amount"]) for o in quote["options"]],
                         [("20000.00","package",None)])
        blocked=stay_options.evaluate(self.org,arrival="2026-12-31",departure="2027-01-03",
                                      guests=2,category="standard_twin",adults_only=True)
        self.assertEqual((blocked["status"],blocked["quotes"][0]["status"]),("available","unknown"))
        stopped=stay_options.evaluate(self.org,arrival="2027-03-15",departure="2027-03-16",
                                      guests=2,category="standard_twin",adults_only=True)
        self.assertEqual((stopped["status"],stopped["quotes"][0]["status"]),("available","unknown"))
        # No eligibility for the restricted retreat-pass campaign.
        retreat=stay_options.evaluate(self.org,arrival="2027-01-30",departure="2027-02-01",
                                      guests=2,category="standard_twin",adults_only=True)["quotes"][0]
        self.assertEqual([(o["rate_id"],o["total"]) for o in retreat["options"]],[("rate-a","10000.00")])

    def test_readonly_and_bounded_pms_options_no_price(self):
        base={"source":"pms_snapshot","status":"unavailable","reason":"no_units","checked_at":timezone.now().isoformat(),
              "data_as_of":timezone.now().isoformat(),"arrival":self.iso(1),"departure":self.iso(5),"guests":2,
              "categories":[{"code":"standard_twin","capacity":2,"available_units":0}]}
        with patch("axon.stay_options.inventory.lookup",return_value=base) as read:
            r=self.call_options(1,5,nearby=True,adults_only=True)
            self.assertEqual(read.call_count,8)
            self.assertEqual(r["alternatives"],[])
            self.assertIsNone(r["quotes"][0]["valid_until"])


def date_delta(start,end):
    from datetime import date
    return (date.fromisoformat(end)-date.fromisoformat(start)).days
