"""PostgreSQL contract of the local room ledger, including simultaneous attempts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone as utc
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from . import inventory as inv
from .models import Audit, InventoryHold, InventoryLedger, InventoryUnit, Membership, Organization
from .studio import Conflict


DAY = datetime(2030, 1, 10, 7, tzinfo=utc.utc)


class Fixture:
    def setUp(self):
        super().setUp()
        self.clock = self.enterContext(patch.object(timezone, "now", return_value=DAY))
        self.org = Organization.objects.create(name="Synthetic local", slug="nomad-lab")
        self.admin = Membership.objects.create(tenant=self.org, role="admin",
                        user=get_user_model().objects.create_user("inventory-admin"))
        self.emp = Membership.objects.create(tenant=self.org, role="employee",
                        user=get_user_model().objects.create_user("inventory-staff"))
        self.other = Organization.objects.create(name="Unconnected hotel", slug="second")
        self.outsider = Membership.objects.create(tenant=self.other, role="admin",
                        user=get_user_model().objects.create_user("second-admin"))
        self.assertTrue(inv.seed_local_inventory(self.org))

    def query(self, first=1, last=3, guests=2, category="comfort", tenant=None):
        return inv.lookup(tenant or self.org, arrival=self.iso(first), departure=self.iso(last),
                          guests=guests, category=category)

    @staticmethod
    def iso(i):
        return (DAY.date()+timedelta(days=i)).isoformat()

    def command(self, first=2, last=4, category="comfort"):
        return {"action":"hold", "arrival":self.iso(first), "departure":self.iso(last), "guests":2,
                "category":category, "request_id":str(uuid4())}

    def call(self, body):
        return inv.change(self.org, self.admin, body)


@override_settings(LOCAL=True, AXON_FIXTURES=True)
class InventoryContract(Fixture, TestCase):
    def test_fixture_is_idempotent_scoped_local_only(self):
        self.assertFalse(inv.seed_local_inventory(self.org))
        self.assertFalse(inv.seed_local_inventory(self.other))
        self.assertEqual(InventoryUnit.objects.count(), 6)
        self.assertEqual(self.query(tenant=self.other)["reason"], "no_source")
        with override_settings(AXON_FIXTURES=False):
            self.assertFalse(inv.seed_local_inventory(self.org))
            self.assertEqual(self.query()["source"], "none")
            with self.assertRaisesMessage(Conflict, "inventory_unknown"):
                self.call(self.command())

    @override_settings(LOCAL=False, AXON_FIXTURES=False)
    def test_external_read_source_can_never_become_a_local_hold(self):
        with patch("axon.pms_snapshot.lookup_if_configured", return_value=None) as provider:
            self.assertEqual(self.query()["status"], "unknown")
            self.assertEqual(provider.call_args.args[0].pk, self.org.pk)
            with self.assertRaisesMessage(Conflict, "inventory_unknown"):
                self.call(self.command())

    def test_local_unconfigured_tenant_never_consults_external_feed(self):
        with patch("axon.pms_snapshot.lookup_if_configured") as provider:
            self.assertEqual(self.query(tenant=self.other)["status"], "unknown")
            provider.assert_not_called()

    def test_whole_stay_continuity_and_exclusive_departure(self):
        self.assertEqual(self.query(1, 3, category="standard_twin")["categories"][0]["available_units"], 1)
        self.assertEqual(self.query(3, 5, category="standard_twin")["categories"][0]["available_units"], 1)
        self.assertEqual(self.query(1, 5, category="standard_twin")["reason"], "no_units")
        self.assertEqual(self.query(5, 6, category="standard_twin")["categories"][0]["available_units"], 2)
        self.assertEqual(self.query(1, 5, category="standard_double")["categories"][0]["available_units"], 1)

    def test_source_horizon_capacity_and_missing_room_rows(self):
        self.assertEqual(self.query(2, 3, 5, None)["reason"], "capacity")
        self.assertEqual(self.query(179, 180)["status"], "available")
        self.assertEqual(self.query(179, 181)["reason"], "outside_horizon")
        self.assertEqual(self.query(-1, 1)["reason"], "outside_horizon")
        self.assertEqual(set(self.query(1, 2, 1, None)["categories"][0]), {"label","code","available_units","capacity"})
        InventoryUnit.objects.filter(category="standard_double").delete()
        self.assertEqual(self.query(category=None)["status"], "unknown")
        self.assertEqual(self.query(category="standard_double")["status"], "unknown")
        self.assertEqual(self.query(category="comfort")["status"], "available")

    def test_malformed_and_unsupported_inputs_do_not_mutate(self):
        count = InventoryHold.objects.count()
        cases = [
            (self.iso(1), self.iso(1),2,None), (self.iso(1), self.iso(32),2,None),
            ("01.02.2030",self.iso(4),2,None), ("2030-02-30","2030-03-02",2,None),
            (self.iso(1),self.iso(4),True,None), (self.iso(1),self.iso(4),2,[]),
            (self.iso(1),self.iso(4),9,None), (self.iso(1),self.iso(4),2,"unknown"),
        ]
        for start,end,n,category in cases:
            with self.subTest(case=(start,end,n,category)), self.assertRaises(ValueError):
                inv.lookup(self.org,arrival=start,departure=end,guests=n,category=category)
        self.assertEqual(InventoryHold.objects.count(),count)

    def test_replay_conflict_release_and_audit(self):
        cmd=self.command()
        opened=self.call(cmd)
        hold=opened["hold"]["id"]
        self.assertFalse(opened["duplicate"])
        self.assertTrue(self.call(cmd)["duplicate"])
        with self.assertRaisesMessage(Conflict,"inventory_idempotency_conflict"):
            self.call(dict(cmd,guests=3))
        self.assertEqual(self.query(2,4)["status"],"unavailable")
        for action in ("confirm","cancel"):
            request={"action":action,"hold_id":hold}
            self.assertFalse(self.call(request)["duplicate"])
            self.assertTrue(self.call(request)["duplicate"])
        with self.assertRaisesMessage(Conflict,"inventory_hold_closed"):
            self.call({"action":"confirm","hold_id":hold})
        self.assertEqual(self.query(2,4)["status"],"available")
        self.assertEqual(Audit.objects.filter(tenant=self.org,topic__startswith="inventory.").count(),3)
        self.assertEqual(self.call(cmd)["hold"]["state"],"cancelled")

    def test_expiration_on_the_exact_boundary_and_reallocation(self):
        first=self.call(self.command())["hold"]["id"]
        self.clock.return_value=DAY+inv.HOLD_TTL
        self.assertEqual(self.query(2,4)["status"],"available")
        with self.assertRaisesMessage(Conflict,"inventory_hold_expired"):
            self.call({"action":"confirm","hold_id":first})
        self.call(self.command())
        self.assertEqual(InventoryHold.objects.get(pk=first).state,"expired")

    def test_cross_tenant_and_role(self):
        for wrong_actor in (self.emp, self.outsider):
            with self.assertRaises(PermissionDenied):
                inv.change(self.org,wrong_actor,self.command())
        self.emp.enabled=False
        self.emp.save(update_fields=["enabled"])
        with self.assertRaises(PermissionDenied):
            inv.staff_snapshot(self.org,self.emp,arrival=self.iso(1),departure=self.iso(2),guests=2)
        self.assertFalse(InventoryLedger.objects.filter(tenant=self.other).exists())

    def test_db_exclusion_and_unit_tenant_binding(self):
        unit=InventoryUnit.objects.get(code="C301")
        def insert(tenant,start,end):
            return InventoryHold.objects.create(tenant=tenant,unit=unit,actor=None,request_id=uuid4(),
                        arrival=self.iso(start),departure=self.iso(end),guests=2,state="confirmed")
        # C301 is occupied [7,10). DB, not just service branching, rejects overlap.
        with self.assertRaises(IntegrityError), transaction.atomic():
            insert(self.org,9,11)
        self.assertIsNotNone(insert(self.org,10,11).id)
        with self.assertRaises(IntegrityError), transaction.atomic():
            insert(self.other,12,13)
        with self.assertRaisesMessage(Conflict, "inventory_unavailable"):
            self.call(self.command(9,11))


@override_settings(LOCAL=True, AXON_FIXTURES=True)
class InventoryRace(Fixture,TransactionTestCase):
    def race(self, same):
        cmd=self.command()
        barrier=Barrier(2)
        def write(body):
            try:
                barrier.wait(timeout=6)
                try:
                    result=inv.change(self.org,self.admin,body)
                    return result["hold"]["id"],result["duplicate"]
                except Conflict as exc:
                    return str(exc),False
            finally:
                connections.close_all()
        other=cmd if same else {**cmd,"request_id":str(uuid4())}
        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(write,(cmd,other)))

    def test_two_guests_competing_for_last_physical_unit(self):
        before=InventoryHold.objects.count()
        outcomes=self.race(False)
        self.assertEqual(sum(x[0]=="inventory_unavailable" for x in outcomes),1)
        self.assertEqual(InventoryHold.objects.count(),before+1)

    def test_simultaneous_replays_share_one_hold(self):
        before=InventoryHold.objects.count()
        a,b=self.race(True)
        self.assertEqual(a[0],b[0])
        self.assertNotEqual(a[1],b[1])
        self.assertEqual(InventoryHold.objects.count(),before+1)


    def test_disconnected_writer_fails_fast_on_a_busy_property(self):
        ready, release = Event(), Event()

        def blocker():
            try:
                with transaction.atomic(), connection.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                                [f"axon:room-ledger:{self.org.pk}"])
                    ready.set()
                    if not release.wait(8):
                        raise TimeoutError("test driver did not release the property")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(1) as pool:
            worker = pool.submit(blocker)
            try:
                self.assertTrue(ready.wait(5))
                # Honour a shorter DBA setting, not just the service's default cap.
                with transaction.atomic(), connection.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout='80ms'")
                    with self.assertRaisesMessage(Conflict, "inventory_busy"):
                        self.call(self.command())
                    cur.execute("SHOW lock_timeout")
                    self.assertEqual(cur.fetchone()[0], "80ms")
            finally:
                release.set()
                worker.result(timeout=5)
        self.assertEqual(self.query(2, 4)["status"], "available")
