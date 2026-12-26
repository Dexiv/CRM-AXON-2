"""Calendar and immutable local replacement on actual PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from . import inventory as inv
from .inventory_calendar import calendar
from .models import Audit, InventoryHold, InventoryUnit, InventoryLedger
from .studio import Conflict
from .test_inventory import Fixture, DAY


def move(hold,arrival,departure,category=None,guests=None):
    return {"action":"reschedule","hold_id":hold["id"],"expected_state":hold["state"],
            "expected_version":hold["version"],"arrival":arrival,"departure":departure,
            "category":category or hold["category"],"guests":guests or hold["guests"],"request_id":str(uuid4())}


@override_settings(LOCAL=True,AXON_FIXTURES=True)
class CalendarTests(Fixture,TestCase):
    def calendar(self,first=0,last=5,actor=None,category=None,**kw):
        return calendar(self.org,actor or self.admin,arrival=self.iso(first),departure=self.iso(last),
                        category=category,**kw)

    def test_role_scoped_calendar_partition_and_boundaries(self):
        full=self.calendar()
        employee=self.calendar(actor=self.emp)
        aggregate=self.calendar(include_details=False)
        self.assertEqual(full["status"],"known")
        self.assertEqual(full["days"],employee["days"])
        self.assertEqual(full["days"],aggregate["days"])
        self.assertEqual((employee["units"],employee["history"],employee["events"],employee["can_manage"]),([],[],[],False))
        self.assertEqual((aggregate["units"],aggregate["history"],aggregate["events"]),([],[],[]))
        self.assertEqual(len(full["units"]),6)
        self.assertEqual([d["date"] for d in full["days"]],[self.iso(n) for n in range(5)])
        for day in full["days"]:
            for c in day["categories"]:
                self.assertEqual(c["total_units"],c["in_service_units"]+c["out_of_service_units"])
                self.assertEqual(c["in_service_units"],c["free_units"]+c["held_units"]+c["confirmed_units"])
        by_code={x["code"]:x for x in full["units"]}
        self.assertEqual([n["state"] for n in by_code["T101"]["nights"]],
                         ["free","confirmed","confirmed","free","free"])
        self.assertEqual([n["state"] for n in by_code["T102"]["nights"]],
                         ["free","free","free","confirmed","confirmed"])
        self.assertTrue(all(n["state"]=="out_of_service" for n in by_code["D202"]["nights"]))
        self.assertEqual(self.calendar(1,2,category="family")["days"][0]["categories"][0]["code"],"family")
        self.assertEqual(self.calendar(-1,1)["reason"],"outside_horizon")
        with self.assertRaises(PermissionDenied):
            self.calendar(actor=self.outsider)
        foreign=calendar(self.other,self.outsider,arrival=self.iso(0),departure=self.iso(1))
        self.assertEqual((foreign["source"],foreign["status"],foreign["days"]),("none","unknown",[]))

    def test_replacement_replay_link_expiry_and_history(self):
        original=self.command()
        initial=self.call(original)["hold"]
        command=move(initial,self.iso(3),self.iso(5))
        receipt=self.call(command)
        moved=receipt["hold"]
        self.assertFalse(receipt["duplicate"])
        self.assertEqual(moved["state"],"held")
        self.assertEqual(moved["expires_at"],initial["expires_at"])
        self.assertEqual(moved["replaces_id"],initial["id"])
        self.assertEqual(moved["unit"],initial["unit"])
        replay=self.call(original)
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["hold"]["state"],"cancelled")
        self.assertEqual(replay["hold"]["replaced_by_id"],moved["id"])
        self.assertEqual(replay["hold"]["arrival"],initial["arrival"])
        self.assertTrue(self.call(command)["duplicate"])
        with self.assertRaisesMessage(Conflict,"inventory_idempotency_conflict"):
            self.call(dict(command,guests=3))
        with self.assertRaisesMessage(Conflict,"inventory_idempotency_conflict"):
            self.call(dict(original,arrival=self.iso(3)))
        with self.assertRaisesMessage(Conflict,"inventory_hold_closed"):
            self.call(move(initial,self.iso(4),self.iso(6)))
        hist=self.calendar(1,6,category="comfort")
        self.assertEqual({h["state"] for h in hist["history"]},{"held","cancelled"})
        self.assertEqual(hist["days"][1]["categories"][0]["cancelled_holds"],1)
        self.assertEqual(hist["days"][1]["categories"][0]["free_units"],1)
        self.assertEqual(hist["days"][2]["categories"][0]["held_units"],1)
        event=next(e for e in hist["events"] if e["action"]=="reschedule")
        self.assertEqual(event["before"]["id"],initial["id"])
        self.assertEqual(event["after"]["id"],moved["id"])
        self.assertEqual(event["before"]["state"],"held")
        self.assertEqual(event["after"]["state"],"held")

    def test_failed_move_retains_original_and_does_not_log_success(self):
        original=self.call(self.command())["hold"]
        for a,b,reason in ((8,9,"inventory_unavailable"),(2,4,"inventory_no_change"),(179,181,"inventory_unknown")):
            with self.subTest(a=a,b=b), self.assertRaisesMessage(Conflict,reason):
                self.call(move(original,self.iso(a),self.iso(b)))
        self.assertEqual(InventoryHold.objects.get(pk=original["id"]).state,"held")
        self.assertEqual(Audit.objects.filter(tenant=self.org,topic="inventory.reschedule").count(),0)
        self.assertEqual(self.query(2,4)["status"],"unavailable")

    def test_confirmed_move_requires_current_version_and_preserves_state(self):
        h=self.call(self.command())["hold"]
        confirmed=self.call({"action":"confirm","hold_id":h["id"]})["hold"]
        with self.assertRaisesMessage(Conflict,"inventory_hold_changed"):
            self.call(move(h,self.iso(3),self.iso(6)))
        moved=self.call(move(confirmed,self.iso(3),self.iso(6)))["hold"]
        self.assertEqual(moved["state"],"confirmed")
        self.assertEqual(InventoryHold.objects.get(pk=h["id"]).expires_at,InventoryHold.objects.get(pk=moved["id"]).expires_at)
        with self.assertRaises(ValueError):
            bad=move(moved,self.iso(4),self.iso(6))
            self.call(dict(bad,expected_version="stale"))
        self.assertEqual(self.call({"action":"cancel","hold_id":moved["id"]})["hold"]["state"],"cancelled")

    def test_expiry_does_not_become_renewal_and_history_stays_readonly(self):
        h=self.call(self.command())["hold"]
        self.clock.return_value=DAY+inv.HOLD_TTL
        result=self.calendar(2,4,category="comfort")
        self.assertEqual(result["history"][0]["state"],"expired")
        self.assertEqual(result["days"][0]["categories"][0]["expired_holds"],1)
        self.assertEqual(result["days"][0]["categories"][0]["free_units"],1)
        with self.assertRaisesMessage(Conflict,"inventory_hold_expired"):
            self.call(move(h,self.iso(3),self.iso(5)))
        # Calendar reads neither mutate expiry state nor create audit.
        self.assertEqual(InventoryHold.objects.get(pk=h["id"]).state,"held")
        self.assertFalse(Audit.objects.filter(tenant=self.org,topic="inventory.reschedule").exists())

    def test_database_rejects_rewrite_or_reopening_and_foreign_predecessor(self):
        h=self.call(self.command())["hold"]
        with self.assertRaises(IntegrityError),transaction.atomic():
            InventoryHold.objects.filter(pk=h["id"]).update(arrival=self.iso(1))
        self.call({"action":"cancel","hold_id":h["id"]})
        with self.assertRaises(IntegrityError),transaction.atomic():
            InventoryHold.objects.filter(pk=h["id"]).update(state="confirmed")
        with connection.cursor() as cur:
            cur.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname='inv_replaces_local'")
            self.assertIn("FOREIGN KEY (tenant_id, replaces_id)",cur.fetchone()[0])
        key=uuid4()
        with self.assertRaises(IntegrityError),transaction.atomic():
            InventoryHold.objects.create(pk=key,tenant=self.org,unit=InventoryUnit.objects.get(code="C301"),
                      actor=self.admin,request_id=uuid4(),arrival=self.iso(2),departure=self.iso(4),
                      guests=2,state="held",expires_at=DAY+inv.HOLD_TTL,replaces_id=key,replaces_state="held")
        foreign_ledger=InventoryLedger.objects.create(tenant=self.other,start=DAY.date(),end=DAY.date().replace(month=2))
        unit=InventoryUnit.objects.create(tenant=self.other,code="other",category="comfort",capacity=3)
        with self.assertRaises(IntegrityError),transaction.atomic():
            InventoryHold.objects.create(tenant=self.other,unit=unit,actor=self.outsider,
                    request_id=uuid4(),arrival=self.iso(1),departure=self.iso(3),guests=2,
                    state="held",expires_at=DAY+inv.HOLD_TTL,replaces_id=h["id"],replaces_state="held")


@override_settings(LOCAL=True,AXON_FIXTURES=True)
class ReplacementRace(Fixture,TransactionTestCase):
    def race(self,a,b):
        barrier=Barrier(2)
        def invoke(body):
            try:
                barrier.wait(timeout=6)
                try:
                    r=self.call(body)
                    return r["hold"]["id"],r["duplicate"]
                except Conflict as e:
                    return str(e),False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(invoke,(a,b)))

    def test_identical_retries_and_distinct_concurrent_replacements(self):
        h=self.call(self.command())["hold"]
        cmd=move(h,self.iso(3),self.iso(6))
        a,b=self.race(cmd,cmd)
        self.assertEqual(a[0],b[0])
        self.assertNotEqual(a[1],b[1])
        first=inv._serialize(InventoryHold.objects.get(pk=a[0]),DAY)
        outcomes=self.race(move(first,self.iso(4),self.iso(6)),move(first,self.iso(5),self.iso(7)))
        self.assertEqual(sum(x[0]=="inventory_hold_closed" for x in outcomes),1)
        self.assertEqual(InventoryHold.objects.filter(replaces_id=first["id"]).count(),1)

    def test_two_moves_compete_for_one_unit_loser_keeps_old(self):
        one=self.call(self.command(1,2))["hold"]
        two=self.call(self.command(3,4))["hold"]
        outcomes=self.race(move(one,self.iso(5),self.iso(7)),move(two,self.iso(5),self.iso(7)))
        self.assertEqual(sum(x[0]=="inventory_unavailable" for x in outcomes),1)
        old=[InventoryHold.objects.get(pk=h["id"]).state for h in (one,two)]
        self.assertCountEqual(old,["cancelled","held"])
        self.assertEqual(InventoryHold.objects.filter(replaces_id__in=[one["id"],two["id"]]).count(),1)

