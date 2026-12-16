"""Cross-module checks on synthetic data; no calls to a hotel, model or database."""
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from unittest import TestCase
from dataclasses import replace

from .exely import Binding, normalize, search, still_valid
from .gate import submit
from .memory.reducer import Event, Scope, apply, start, Stale
from .profiles.validator import allowed, load_profile

BINDING = Binding("org", "demo-property", "KGS",
                  (("Twin","room-t","rate-a"),("Family","room-f","rate-b")), 1)
DATE = date(2027,1,9)
HOTEL = dict(check_in="2027-01-10",check_out="2027-01-12",adults=2,
             rooms=1,children_ages="none",category="Twin")
SPORT = dict(service="yoga",kind="class",participants=1,session_id="yoga-10-17")


def payload(**changes):
    row = dict(propertyId="demo-property", roomType={"id":"room-t"},
               ratePlan={"id":"rate-a"}, guestCount={"adultCount":2,"childAges":[]},
               stayDates=dict(arrivalDateTime="2027-01-10T14:00",departureDateTime="2027-01-12T12:00"),
               availability=1, currencyCode="KGS", total=dict(priceBeforeTax=8500,taxAmount=0),
               mealPlanCode="RoomOnly",cancellationPolicy={"freeCancellationPossible":False})
    row.update(changes)
    return json.dumps({"roomStays":[row],"warnings":None})


def event(s, event_kind, now=100, **values):
    return apply(s,Event(s.scope,"event-"+str(s.seq+1),s.seq+1,event_kind,values),now=now)


def initial(code="hotel"):
    s = start(Scope("org","chat","case",code,1))
    return event(s,"fields", **(HOTEL if code=="hotel" else SPORT))


def read(s, raw=None, http=200, now=100, binding=BINDING):
    return normalize(search(s,binding,DATE),payload() if raw is None else raw,
                     http=http,observed=100,now=now,ttl=60)


def accept(s):
    s = event(s,"offer",based_on=s.seq,offer_id="O1",expires_at=160)
    s = event(s,"fields",contact="tester@example.invalid")
    return event(s,"consent",offer_id="O1",now=102)


def command(s,**opts):
    profile = load_profile(Path(__file__).parent/'profiles'/(s.scope.profile+'.json'))
    args=dict(now=104,verified_offer_id="O1",verified_seq=s.seq,permitted=frozenset({"request"}))
    return submit(s,profile,"offered",**(args|opts))


class CrossTests(TestCase):
    def test_same_profile_id_but_different_revision(self):
        s=accept(initial())
        p=load_profile(Path(__file__).parent/'profiles'/'hotel.json')
        p['handoff']='front_desk'
        with self.assertRaises(ValueError):
            submit(s,p,'offered',now=104,verified_offer_id="O1",verified_seq=s.seq,
                   permitted=frozenset({"request"}))

    def test_normalized_offer_then_local_request(self):
        s=initial()
        before=read(s).offers[0]
        self.assertEqual(before.amount,Decimal("8500.00"))
        self.assertNotIn("contact",before.query.params())
        s=accept(s)
        fresh=read(s,payload(availability=2),now=104).offers[0]
        self.assertTrue(still_valid(before,fresh,s,104))
        self.assertEqual(command(s).next_stage,"requested")

    def test_sport_same_command_and_gates(self):
        s=accept(initial("sport"))
        self.assertEqual(command(s).next_stage,"requested")
        self.assertRaises(ValueError,command,event(s,'fields',participants=2))

    def test_forged_or_stale_result(self):
        s=accept(initial())
        for patch in [dict(permitted=frozenset()),dict(verified_offer_id="other"),
                      dict(verified_seq=1),dict(now=160)]:
            self.assertRaises(ValueError,command,s,**patch)
        self.assertRaises(ValueError,command,event(s,"handoff",reason="customer"))

    def test_late_result_after_correction(self):
        s=initial()
        newer=event(s,"fields",check_out="2027-01-11")
        with self.assertRaises(Stale):
            event(newer,"offer",based_on=s.seq,expires_at=160,offer_id="old")
        self.assertEqual(read(newer).state,'unknown')

    def test_money_format_changes_evidence_but_not_terms(self):
        old = read(initial()).offers[0]
        s = accept(initial())
        for price, tax in [(8500.0, 0), (8500, 0.0), (8500.0, -0.0)]:
            with self.subTest(price=price, tax=tax):
                raw = payload(total=dict(priceBeforeTax=price, taxAmount=tax))
                fresh = read(s, raw, now=104).offers[0]
                self.assertNotEqual(old.evidence_hash, fresh.evidence_hash)
                self.assertEqual(old.terms_hash, fresh.terms_hash)
                self.assertTrue(still_valid(old, fresh, s, 104))

    def test_amount_policy_and_catalog_must_be_reconfirmed(self):
        old=read(initial()).offers[0]
        s=accept(initial())
        for fresh in [read(s,payload(total=dict(priceBeforeTax=9000,taxAmount=0))),
                      read(s,payload(total=dict(priceBeforeTax=8500.01,taxAmount=0))),
                      read(s,payload(total=dict(priceBeforeTax=8500,taxAmount=0,other="changed"))),
                      read(s,payload(cancellationPolicy=dict(freeCancellationPossible=True,
                                  freeCancellationDeadlineUtc="2027-01-09T13:00Z"))),
                      read(s,binding=replace(BINDING,revision=2))]:
            self.assertFalse(still_valid(old,fresh.offers[0],s,104))

    def test_family_not_inferred(self):
        s=event(initial(),"fields",category="Family")
        self.assertFalse(read(s).offers)
        self.assertEqual(read(s,payload(roomType={"id":"room-f"},ratePlan={"id":"rate-b"})).state,
                         'available')

    def test_age_order_and_cross_tenant(self):
        s=event(initial(),"fields",children_ages="7,3")
        self.assertEqual(search(s,BINDING,DATE).params()['childAges'],[3,7])
        self.assertEqual(read(s).state,"unknown")
        self.assertRaises(ValueError,search,s,replace(BINDING,tenant="other"),DATE)
        self.assertRaises(ValueError,search,event(s,"fields",rooms=2),BINDING,DATE)

    def test_unknown_is_not_no_inventory(self):
        s=initial()
        for status in (401,403,429,503):
            self.assertEqual(read(s,http=status).state,"unknown")
        for raw in ['{}','{"roomStays":[],"warnings":[{}]}','{"roomStays":[],"roomStays":[]}',
                    payload(availability=True),payload(availability=None),payload(propertyId="other"),
                    payload(currencyCode="USD"),payload(total={"priceBeforeTax":8000,"taxAmount":40}),
                    payload(availableDiscounts=[dict(amount=50)]),payload(ratePlan={"id":"other"}),
                    payload(total={"priceBeforeTax":0.005,"taxAmount":0})]:
            self.assertEqual(read(s,raw).state,"unknown")
        self.assertEqual(read(s,now=160).state,"unknown")
        self.assertEqual(read(s,'{"roomStays":[]}').state,"unavailable")
        self.assertEqual(read(s,payload(availability=0)).state,"unavailable")

    def test_missing_age_does_not_mean_no_children(self):
        s=event(initial(),"fields",children_ages=None)
        self.assertRaises(ValueError,search,s,BINDING,DATE)
        p=load_profile(Path(__file__).parent/'profiles'/'hotel.json')
        self.assertNotIn('search',allowed(p,'intake',{k:v.value for k,v in s.fields.items()}))

