"""3.1.1–3.1.2, 3.2.1–3.2.3. Independent sales in one authenticated web chat."""
from datetime import timedelta

from django.test import TestCase, override_settings

from .extensions import sales_flow
from .models import Case, CaseEvent, Conversation, Customer, Message, Offer, Operation
from .test_api import HOTEL, NOW, RETREAT, STAY, Lab, accept, command


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class MultiCaseSalesTests(Lab, TestCase):
    def split(self):
        first = self.guest.get(self.path).json()["case_id"]
        created = self.send(command("new_case"))
        self.assertEqual((created["case_number"], created["stage"]), (2, "intake"))
        second = created["case_id"]
        self.assertNotEqual(first, second)
        empty = self.read(second)
        self.assertEqual((empty["fields"], empty["offer"]), ({}, None))
        return first, second

    def read(self, case, client=None):
        response = (client or self.guest).get(self.path, {"case_id": case})
        self.assertEqual(response.status_code, 200, response.content)
        detail = response.json()
        self.assertEqual(detail["case_id"], case)
        return detail

    def quote(self, case, **options):
        return self.send(command("quote", case_id=case, **options))

    def grant(self, case, enabled):
        self.send(command("grant", case_id=case, enabled=enabled,
                          entitlement="retreat-2027", reason="Список участников"), client=self.admin)

    def test_three_adults_on_second_trip_only_with_explicit_target(self):
        original = self.send(command("quote", fields=STAY))
        first, second = self.split()
        package = original["offer"]
        regular = self.quote(second, fields=RETREAT)["offer"]
        self.assertEqual((package["rate_id"], package["total"]), ("ny-package", "20000.00"))
        self.assertEqual((regular["rate_id"], regular["total"]), ("rate-a", "10000.00"))

        change = command("quote", fields={"adults": 3})
        self.assertEqual(self.send(change, 409)["error"], "case_required")
        self.assertEqual(self.read(second)["offer"], regular)
        corrected = self.send({**change, "case_id": second})
        self.assertEqual((corrected["stage"], corrected["reason"]), ("intake", "no_match"))
        self.assertIsNone(self.read(second)["offer"])
        self.send({**accept(regular), "case_id": second}, 409)
        self.assertEqual(self.read(second)["fields"], {**RETREAT, "adults": 3})
        unchanged = self.read(first)
        self.assertEqual(unchanged["revision"], original["revision"])
        self.assertEqual((unchanged["fields"], unchanged["offer"]), (STAY, package))
        self.assertEqual(self.send({**accept(package), "case_id": first})["stage"], "requested")
        self.assertEqual(str(Operation.objects.get().offer_id), package["id"])

    def test_unfinished_rate_choice_and_price_change_are_local(self):
        first, second = self.split()
        self.grant(first, True)
        incomplete = {k: v for k, v in RETREAT.items() if k != "rooms"}
        for case, rate in ((first, "rate-a"), (second, "retreat-pass")):
            result = self.quote(case, fields=incomplete, rate_id=rate)
            self.assertEqual(result["missing"], ["rooms"])
        discounted = self.quote(second, fields={"rooms": 1})["offer"]
        self.assertEqual(discounted["total"], "8000.00")
        self.assertEqual(Offer.objects.get(pk=discounted["id"]).evidence["grant"], "retreat-2027")
        self.assertEqual(Case.objects.get(pk=first).focus["pending_rate"]["id"], "rate-a")
        full = self.quote(first, fields={"rooms": 1})["offer"]
        self.assertEqual((full["rate_id"], full["total"]), ("rate-a", "10000.00"))
        replaced = self.quote(second, rate_id="rate-a")["offer"]
        self.assertEqual(replaced["total"], "10000.00")
        self.send({**accept(discounted), "case_id": second}, 409)
        self.assertEqual(self.read(first)["offer"], full)
        self.assertEqual(self.read(second)["offer"], replaced)
        self.assertFalse(Operation.objects.exists())

    def test_revocation_in_other_case_blocks_only_entitlement_based_offer(self):
        first, second = self.split()
        self.grant(first, True)
        full = self.quote(first, fields=RETREAT, rate_id="rate-a")["offer"]
        discounted = self.quote(second, fields=RETREAT)["offer"]
        self.assertEqual(discounted["rate_id"], "retreat-pass")
        self.grant(first, False)
        self.assertIsNone(self.read(second)["offer"])
        self.send({**accept(discounted), "case_id": second}, 409)
        self.assertEqual(self.read(first)["offer"], full)
        self.assertEqual(self.quote(second)["choices"], ["rate-a"])

    def test_equal_prices_do_not_make_offers_consent_or_retries_interchangeable(self):
        first, second = self.split()
        request = command("quote", case_id=first, fields=STAY)
        a = self.send(request)["offer"]
        self.assertTrue(self.send(request)["duplicate"])
        self.assertEqual(self.send({**request, "case_id": second}, 409)["error"], "event_collision")
        self.assertEqual(self.read(second)["fields"], {})
        b = self.quote(second, fields=STAY)["offer"]
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(Offer.objects.count(), 2)
        for case, other in ((first, b), (second, a)):
            self.send({**accept(other), "case_id": case}, 409)
            self.assertEqual(self.read(case)["fields"], STAY)
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(Customer.objects.get().contacts, {})

        submit = {**accept(b), "case_id": second}
        self.assertEqual(self.send(submit)["stage"], "requested")
        self.assertTrue(self.send(submit)["duplicate"])
        self.send({**submit, "case_id": first, "offer_id": a["id"]}, 409)
        sibling = self.read(first, self.admin)
        self.assertEqual(sibling["contacts"], submit["fields"])
        self.assertEqual((sibling["fields"], sibling["operations"], sibling["offer"]), (STAY, [], a))
        self.assertEqual(self.send({**accept(a), "case_id": first})["stage"], "requested")
        self.assertEqual(Operation.objects.count(), 2)
        for case, offer in ((first, a), (second, b)):
            consent = CaseEvent.objects.get(case_id=case, kind="consent")
            self.assertEqual(consent.payload["offer_id"], offer["id"])
            detail = self.read(case, self.admin)
            self.assertEqual([row["offer_id"] for row in detail["operations"]], [offer["id"]])
            self.assertEqual([row["id"] for row in detail["offer_history"]], [offer["id"]])

    def test_expiry_uses_each_issuance_time(self):
        first, second = self.split()
        old = self.quote(first, fields=STAY)["offer"]
        self.now.return_value = NOW + timedelta(minutes=4)
        recent = self.quote(second, fields=RETREAT)["offer"]
        self.now.return_value = NOW + timedelta(minutes=5)
        self.send({**accept(old), "case_id": first}, 409)
        self.assertIsNone(self.read(first)["offer"])
        self.assertEqual(self.read(second)["offer"], recent)
        self.assertEqual(self.send({**accept(recent), "case_id": second})["stage"], "requested")

    def test_new_catalogue_requires_fresh_evidence_even_for_unchanged_rate(self):
        first, second = self.split()
        a = self.quote(first, fields=STAY)["offer"]
        b = self.quote(second, fields=RETREAT)["offer"]
        config = self.admin.get(HOTEL).json()["config"]
        config["catalog"]["rate-a"]["nightly"] = "5100.00"
        self.configure(config)
        for case, previous, amount in ((first, a, "20000.00"), (second, b, "10200.00")):
            self.assertIsNone(self.read(case)["offer"])
            self.send({**accept(previous), "case_id": case}, 409)
            fresh = self.quote(case)
            self.assertEqual((fresh["version"], fresh["offer"]["total"]), (1, amount))
            self.assertNotEqual(fresh["offer"]["id"], previous["id"])
        self.assertFalse(Operation.objects.exists())

    def test_second_fixture_quote_is_not_misclassified_as_deliverable_clarification(self):
        _, second = self.split()
        result = self.quote(second, fields=RETREAT)
        message = Message.objects.get(author="assistant", body=result["reply"])
        self.assertFalse(sales_flow.delivery_allowed(Conversation.objects.get(), message))

    def test_sport_membership_and_class_have_separate_capacity_and_session(self):
        self.open("sport")
        first, second = self.split()
        lesson = {"service": "yoga", "kind": "class", "participants": 2}
        self.assertEqual(self.quote(first, fields=lesson)["missing"], ["session_id"])
        membership = {"service": "yoga", "kind": "membership", "participants": 5}
        passes = self.quote(second, fields=membership)["offer"]
        self.assertEqual((passes["total"], passes["calculation"]["session"]), ("15000.00", None))
        seats = self.quote(first, fields={"session_id": "slot-1"})["offer"]
        self.assertEqual((seats["total"], seats["calculation"]["session"]), ("1000.00", "slot-1"))
        self.assertEqual(self.quote(first, fields={"participants": 5})["reason"], "no_match")
        self.send({**accept(seats), "case_id": first}, 409)
        self.assertEqual(self.read(second)["fields"], membership)
        self.assertEqual(self.read(second)["offer"], passes)
        self.assertEqual(self.send({**accept(passes), "case_id": second})["stage"], "requested")
        self.assertEqual(self.read(first)["stage"], "intake")
