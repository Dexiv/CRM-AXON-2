from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connections, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings

from . import studio
from .models import (Audit, Case, CaseEvent, Customer, Membership, Message, Offer, Operation,
                     Organization, Outbox, Profile)

NOW = datetime(2026, 12, 13, 10, tzinfo=timezone.utc)
BASE = "/api/lab"
HOTEL = BASE + "/profiles/hotel"
STAY = {"check_in": "2026-12-31", "check_out": "2027-01-02", "adults": 2,
        "rooms": 1, "children_ages": "none"}
RETREAT = {**STAY, "check_in": "2027-01-30", "check_out": "2027-02-01"}


def command(action, **extra):
    return dict(action=action, event_id=str(uuid4()), **extra)


def accept(offer):
    return command("accept", offer_id=offer["id"], fields={"contact": "lab@example.invalid"})


def post(client, url, data):
    return client.post(url, data, content_type="application/json")


class Lab:
    @transaction.atomic
    def setUp(self):
        clock = patch("django.utils.timezone.now", return_value=NOW)
        self.now = clock.start()
        self.addCleanup(clock.stop)
        self.org = Organization.objects.create(name="Lab", slug="lab")
        self.admin, self.actor = self.employee("admin", "admin")
        self.guest = Client()
        for name in ("hotel", "sport"):
            studio.change(self.org, self.actor, name, {"action": "create", "revision": 0, "template": name})
            studio.change(self.org, self.actor, name, {"action": "publish", "revision": 1})
        self.open()

    def employee(self, username, role="employee"):
        user = get_user_model().objects.create_user(username=username)
        actor = Membership.objects.create(tenant=self.org, user=user, role=role)
        client = Client()
        client.force_login(user)
        return client, actor

    def open(self, code="hotel"):
        data = post(self.guest, BASE + "/chats", {"profile": code}).json()
        self.path = BASE + "/chats/" + data["id"]
        self.guest = Client(HTTP_X_CHAT_TOKEN=data["token"])

    def send(self, body, status=200, client=None):
        response = post(client or self.guest, self.path, body)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def issue(self, fields=STAY):
        return self.send(command("quote", fields=fields))["offer"]

    def configure(self, cfg):
        saved = post(self.admin, HOTEL, {"action": "save", "config": cfg, "revision": 2}).json()
        self.assertEqual(saved["revision"], 3)
        published = post(self.admin, HOTEL, {"action": "publish", "revision": 3}).json()
        self.assertEqual(published["active"], 2)


@override_settings(AXON_FIXTURES=True)
class ApiTests(Lab, TestCase):
    def test_only_packages_even_when_ordinary_cheaper_or_explicit(self):
        for departure, amount in [("2027-01-01", "12000.00"), ("2027-01-02", "20000.00"),
                                  ("2027-01-04", "32000.00")]:
            offer = self.issue({**STAY, "check_out": departure})
            self.assertEqual((offer["rate_id"], offer["total"]), ("ny-package", amount))
        blocked = self.send(command("quote", rate_id="rate-a"))
        self.assertNotIn("offer", blocked)
        self.assertEqual(blocked["stage"], "intake")
        wrong = self.send(command("quote", fields={"check_out": "2027-01-03"}))
        self.assertEqual(wrong["reason"], "package_dates")
        self.assertFalse(Operation.objects.exists())

    def test_retreat_grant_and_revocation_rechecked(self):
        self.assertEqual(self.issue(RETREAT)["rate_id"], "rate-a")
        grant = dict(entitlement="retreat-2027", reason="Проверка списка")
        self.send(command("grant", enabled=True, **grant), 403)
        self.send(command("grant", enabled=True, **grant), client=self.admin)
        reply = self.send(command("quote"))
        self.assertEqual(reply["choices"], ["rate-a", "retreat-pass"])
        self.assertEqual(reply["offer"]["total"], "8000.00")
        self.assertEqual(reply["offer"]["calculation"]["quantity"], 2)
        self.assertNotIn("grant", reply["offer"])
        self.assertEqual(Offer.objects.get(pk=reply["offer"]["id"]).evidence["grant"], "retreat-2027")
        self.send(command("grant", enabled=False, **grant), client=self.admin)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(reply["offer"]), 409)
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(self.send(command("quote"))["choices"], ["rate-a"])
        self.assertEqual(Audit.objects.filter(topic="customer.grant").count(), 2)

    def test_missing_corrections_and_superseded_offer(self):
        result = self.send(command("quote", fields={"check_in": STAY["check_in"]}))
        self.assertIn("adults", result["missing"])
        previous = self.issue(STAY)
        self.assertNotIn("offer", self.send(command("quote", fields={"adults": 3})))
        latest = self.issue({"adults": 2, "check_out": "2027-01-04"})
        self.send(accept(previous), 409)
        self.assertNotIn("contact", Case.objects.get().fields)
        self.assertEqual(self.send(accept(latest))["stage"], "requested")
        self.assertEqual(Customer.objects.get().contacts, {"contact": "lab@example.invalid"})
        self.assertEqual(Operation.objects.get().kind, "request")
        detail = self.admin.get(self.path).json()
        self.assertEqual(detail["operations"][0]["offer_id"], latest["id"])
        self.assertEqual(len(detail["offer_history"]), 2)
        self.assertNotIn("offer_history", self.guest.get(self.path).json())
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)
        url = BASE + "/cases?q=example&stage=requested"
        self.assertEqual(len(self.admin.get(url).json()["cases"]), 1)

    def test_reusing_entitlement_does_not_grant_next_event(self):
        self.send(command("grant", entitlement="retreat-2027", enabled=True, reason="Список января"),
                  client=self.admin)
        self.assertEqual(self.issue(RETREAT)["rate_id"], "retreat-pass")
        cfg = self.admin.get(HOTEL).json()["config"]
        event = cfg["policy"]["campaigns"][1]
        event.update({"id": "march", "from": "2027-03-01", "until": "2027-03-05",
                      "sales_until": "2027-03-05"})
        self.configure(cfg)
        self.assertEqual(self.admin.get(self.path).json()["entitlements"], [])
        march = {"check_in": "2027-03-01", "check_out": "2027-03-02"}
        self.assertEqual(self.issue(march)["rate_id"], "rate-a")
        self.send(command("grant", entitlement="retreat-2027", enabled=True, reason="Список марта"),
                  client=self.admin)
        self.assertEqual(self.issue(march)["rate_id"], "retreat-pass")

    def test_retries_collision_and_reconnect(self):
        request = command("quote", fields=STAY)
        result = self.send(request)
        self.assertTrue(self.send(request)["duplicate"])
        self.assertEqual(self.guest.get(self.path).json()["offer"], result["offer"])
        self.send({**request, "fields": RETREAT}, 409)
        self.assertEqual(Offer.objects.count(), 1)
        self.assertEqual(Message.objects.count(), 2)
        submit = accept(result["offer"])
        self.send(submit)
        self.assertTrue(self.send(submit)["duplicate"])
        self.send(accept(result["offer"]), 409)
        self.assertEqual(Outbox.objects.count(), 2)
        self.assertEqual(Operation.objects.count(), 1)
        self.assertEqual(self.guest.get(self.path).json()["offer"], None)

    def test_expired_and_forged(self):
        offer = self.issue()
        self.send({**accept(offer), "total": "0"}, 400)
        self.send(command("accept", offer_id=offer["id"]), 400)
        self.send(command("quote", text="Теперь нас трое"), 400)
        self.send(command("quote", fields={"discount": 20}), 400)
        self.send(command("quote", fields={"adults": True}), 400)
        self.send(command("quote", fields={"check_in": "2100-01-01", "check_out": "2100-01-02"}), 400)
        self.now.return_value = NOW + timedelta(minutes=5)
        self.send(accept(offer), 409)
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(Case.objects.get().fields, STAY)

    def test_lost_source_fails_closed(self):
        offer = self.issue()
        with self.settings(AXON_FIXTURES=False):
            self.send(accept(offer), 409)
            result = self.send(command("quote"))
            self.assertEqual(result["mode"], "waiting")
            self.assertNotIn("offer", result)

    def test_handoff_stops_automation_and_restricts_queue(self):
        first, _ = self.employee("first")
        second, _ = self.employee("second")
        offer = self.issue()
        self.send(command("message", text="Теперь нас трое"), 200)
        self.send(accept(offer), 409)
        self.assertEqual(first.get(self.path).status_code, 404)
        self.assertIsNone(first.get(BASE + "/cases").json()["cases"][0]["customer"])
        self.send(command("take"), client=first)
        self.assertEqual(first.get(self.path).json()["reason"], "free_text")
        self.assertEqual(second.get(self.path).status_code, 404)
        self.send(command("reply", text="Я здесь"), 404, second)
        self.send(command("reply", text="Я здесь"), client=first)
        self.send(command("message", text="Спасибо"))
        self.send(command("quote", fields=STAY), 409)
        self.assertEqual(Message.objects.filter(author="assistant").count(), 1)
        self.assertEqual(Case.objects.get().stage, "offered")
        self.assertEqual(first.get(HOTEL).status_code, 403)
        self.send(command("grant", entitlement="retreat-2027", reason="x", enabled=True), 403, first)

    def test_message_limits_and_csrf(self):
        self.send(command("message", text="ы" * 8001), 400)
        self.send(command("message", text="ы" * 8000))
        self.assertEqual(Message.objects.filter(author="client").count(), 1)
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(post(strict, BASE + "/chats", {"profile": "hotel"}).status_code, 403)
        self.assertEqual(self.guest.post(self.path, '{"x":1,"x":2}',
                                         content_type="application/json").status_code, 400)

    def test_isolation_and_wrong_guest(self):
        other = Organization.objects.create(slug="another", name="Other")
        self.assertEqual(self.admin.get("/api/another/cases").status_code, 403)
        self.assertEqual(self.guest.get(self.path.replace("/lab/", "/another/")).status_code, 403)
        guest = self.guest
        self.open()
        self.assertEqual(guest.get(self.path).status_code, 403)
        self.assertEqual(Client().get(self.path).status_code, 403)
        self.assertEqual(Client(HTTP_X_CHAT_TOKEN="bad").get(self.path).status_code, 403)
        self.assertFalse(Case.objects.filter(tenant=other).exists())

    def test_template_clone_and_sport_request(self):
        url = BASE + "/profiles/studio"
        for step in ({"action": "create", "template": "sport", "revision": 0},
                     {"action": "publish", "revision": 1}):
            self.assertEqual(post(self.admin, url, step).status_code, 200)
        self.open("studio")
        missing = self.send(command("quote", fields={"service": "yoga", "kind": "class", "participants": 2}))
        self.assertEqual(missing["missing"], ["session_id"])
        offer = self.issue({"session_id": "slot-1"})
        self.assertEqual(offer["total"], "1000.00")
        self.assertEqual(self.send(accept(offer))["stage"], "requested")

    def test_draft_preview_missing_search_and_bad_import(self):
        cfg = self.admin.get(HOTEL).json()["config"]
        p = cfg["profile"]
        p["fields"].extend({"id": f"custom_{i}", "type": "boolean", "title": "Опция",
                            "required": ["search"] if not i else []} for i in range(45))
        save = {"action": "save", "revision": 2, "config": cfg}
        cfg["policy"]["campaigns"][0]["rates"] = ["rate-a"]
        self.assertEqual(post(self.admin, HOTEL, save).status_code, 400)
        cfg["policy"]["campaigns"][0]["rates"] = ["ny-package"]
        self.assertEqual(post(self.admin, HOTEL, save).status_code, 200)
        self.assertEqual(post(self.admin, HOTEL, save).status_code, 409)
        results = post(self.admin, HOTEL, {"action": "preview", "grants": [],
                                          "steps": [STAY, {"custom_0": False}]}).json()["steps"]
        self.assertEqual(results[0], {"missing": ["custom_0"]})
        self.assertIn("ny-package", results[1]["rates"])
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Message.objects.exists())
        self.assertEqual(Profile.objects.get(code="hotel").active.number, 1)
        self.assertEqual(self.issue()["rate_id"], "ny-package")

    def test_rollback_preserves_current_sales_and_pin(self):
        offer = self.issue()
        cfg = self.admin.get(HOTEL).json()["config"]
        cfg["profile"]["title"] = "Изменённый заголовок"
        cfg["catalog"]["ny-package"]["stock"] = 0
        self.configure(cfg)
        self.send(accept(offer), 409)
        result = post(self.admin, HOTEL, {"action": "rollback", "revision": 4, "number": 1}).json()
        self.assertEqual(result["active"], 3)
        self.assertEqual(result["config"]["profile"]["title"], "Гостиница")
        self.assertEqual(result["config"]["catalog"]["ny-package"]["stock"], 0)
        reply = self.send(command("quote"))
        self.assertEqual(reply["version"], 1)
        self.assertNotIn("offer", reply)

    def test_setup_assistant_can_only_simulate_rules(self):
        original = self.admin.get(HOTEL).json()
        rule = dict(original["config"]["policy"]["campaigns"][1], mode="exclusive")
        proposal = {"action": "propose", "revision": 2, "rule": rule}
        result = post(self.admin, HOTEL, proposal).json()
        self.assertTrue(result["simulation"])
        same_stay = [r for r in result["checks"] if r["check_in"] == "2027-01-30"
                     and r["check_out"] == "2027-01-31"]
        self.assertEqual(same_stay[0]["before"]["rates"], ["rate-a"])
        self.assertEqual(same_stay[0]["after"]["rates"], [])
        self.assertEqual(same_stay[1]["after"]["rates"], ["retreat-pass"])
        self.assertEqual(self.admin.get(HOTEL).json(), original)
        self.assertEqual(self.issue(RETREAT)["rate_id"], "rate-a")
        rule["total"] = "0.01"
        self.assertEqual(post(self.admin, HOTEL, proposal).status_code, 400)
        self.assertEqual(post(self.guest, HOTEL, proposal).status_code, 403)

    def test_closing_single_night_cancels_in_flight_package(self):
        offer = self.issue()
        cfg = self.admin.get(HOTEL).json()["config"]
        cfg["catalog"]["ny-package"]["stop_dates"].append("2027-01-01")
        self.configure(cfg)
        self.send(accept(offer), 409)
        self.assertNotIn("offer", self.send(command("quote")))
        self.assertEqual(self.issue({"check_out": "2027-01-01"})["total"], "12000.00")

    def test_future_sale_day_only_in_simulation(self):
        rule = self.admin.get(HOTEL).json()["config"]["policy"]["campaigns"][0]
        rule["sales_from"] = "2026-12-20"
        proposal = {"action": "propose", "revision": 2, "rule": rule}
        def rates(**opts):
            result = post(self.admin, HOTEL, {**proposal, **opts}).json()
            return next(row["after"]["rates"] for row in result["checks"]
                        if row["check_in"] == STAY["check_in"] and row["check_out"] == STAY["check_out"])
        self.assertEqual(rates(), [])
        self.assertEqual(rates(as_of="2026-12-20"), ["ny-package"])
        self.send(command("quote", fields=STAY, as_of="2026-12-20"), 400)

    def test_offer_not_valid_after_pricing_update(self):
        offer = self.issue()
        cfg = self.admin.get(HOTEL).json()["config"]
        cfg["catalog"]["ny-package"]["packages"]["2"] = "22222.00"
        self.configure(cfg)
        self.send(accept(offer), 409)
        new = self.send(command("quote"))["offer"]
        self.assertEqual(new["total"], "22222.00")
        self.send(accept(new))
        self.assertEqual(Operation.objects.get().offer.evidence["item"]["total"], "22222.00")


@override_settings(AXON_FIXTURES=True)
class RaceTests(Lab, TransactionTestCase):
    def test_only_one_employee_can_take(self):
        self.send(command("handoff"))
        agents = [self.employee(name) for name in ("one", "two")]
        barrier = Barrier(2)

        def take(agent):
            try:
                client, actor = agent
                barrier.wait(timeout=10)
                return post(client, self.path, command("take")).status_code, actor.pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            winner, other = sorted(workers.map(take, agents))
        self.assertEqual((winner[0], other[0]), (200, 404))
        case = Case.objects.get()
        self.assertEqual(case.assignee_id, winner[1])
        self.assertEqual(case.conversation.owner_id, winner[1])
        self.assertEqual(CaseEvent.objects.filter(kind="take").count(), 1)

    def test_two_simultaneous_requests(self):
        offer = self.issue()
        barrier = Barrier(2)
        def submit(_):
            try:
                client = Client(**self.guest.defaults)
                barrier.wait(timeout=10)
                return post(client, self.path, accept(offer)).status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(submit, range(2))), [200, 409])
        self.assertEqual(Operation.objects.count(), 1)
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)

