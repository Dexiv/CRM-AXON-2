"""3.2.1–6. A revised request needs its own calculation and guest consent."""
from datetime import timedelta

from django.test import TestCase, override_settings

from .models import Case, CaseEvent, Message, Offer, Operation
from .test_api import BASE, HOTEL, NOW, RETREAT, Lab, accept, command, post


STAY = dict(RETREAT, category="Twin", check_in="2027-03-05", check_out="2027-03-07")
LESSON = dict(service="yoga", kind="class", participants=2, session_id="slot-1")


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ChangeTests(Lab, TestCase):
    def read(self, case):
        response = self.guest.get(self.path, {"case_id": case})
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()
        self.assertEqual(result["case_id"], case)
        return result

    def submit(self, fields, **private):
        self.original = self.guest.get(self.path).json()["case_id"]
        self.old = self.issue(fields)
        submission = accept(self.old)
        submission["fields"].update(private)
        self.assertEqual(self.send(submission)["stage"], "requested")
        self.before = self.evidence()

    def evidence(self):
        # Save actual journal contents, including identities and timestamps.
        case = Case.objects.get(pk=self.original)
        return (case.fields, case.revision, case.stage,
                list(CaseEvent.objects.filter(case=case).order_by("seq").values()),
                Offer.objects.values().get(case=case), Operation.objects.values().get(case=case))

    def change(self, **fields):
        return command("request_change", case_id=self.original, offer_id=self.old["id"],
                       expected_revision=0, fields=fields)

    def draft(self, event, expected):
        result = self.send(event)
        link, quote = result["aftercare"], result["replacement"]
        child = link["replacement_case_id"]
        self.assertEqual((link["state"], link["revision"]), ("draft", 1))
        self.assertNotEqual(child, self.original)
        self.assertEqual(quote["case_id"], child)
        detail = self.read(child)
        self.assertEqual(detail["fields"], expected)
        self.assertEqual(detail["offer"], quote.get("offer"))
        self.assertFalse(Operation.objects.filter(case_id=child).exists())
        self.assertFalse(CaseEvent.objects.filter(case_id=child, kind="consent").exists())
        self.assertEqual(self.evidence(), self.before)
        return child, quote

    def approve(self, child, fresh):
        self.assertNotEqual(fresh["id"], self.old["id"])
        self.send(accept(self.old) | {"case_id": child}, 409)
        self.send(accept(fresh) | {"case_id": self.original}, 409)
        self.send(command("accept", case_id=child, offer_id=fresh["id"]), 400)
        self.assertEqual(self.read(child)["offer"], fresh)
        approval = accept(fresh) | {"case_id": child, "fields": {"contact": "new@example.invalid"}}
        self.assertEqual(self.send(approval)["stage"], "requested")
        self.assertTrue(self.send(approval)["duplicate"])
        parent = self.read(self.original)
        link = parent["aftercare"]
        self.assertEqual((link["state"], link["offer_id"], link["replacement_case_id"]),
                         ("pending", self.old["id"], child))
        self.assertEqual(parent["fields"], self.before[0])
        self.assertEqual(self.evidence(), self.before)
        self.assertEqual(CaseEvent.objects.get(case_id=child, kind="consent").payload,
                         {"offer_id": fresh["id"]})
        record = Operation.objects.get(case_id=child)
        self.assertEqual((record.kind, record.state, str(record.offer_id)), ("request", "succeeded", fresh["id"]))

    def test_hotel_reuses_party_and_category_but_reprices_and_requires_consent(self):
        self.submit(STAY)
        self.assertEqual(self.old["total"], "10000.00")
        event = self.change(check_out="2027-03-08")
        expected = STAY | event["fields"]
        child, result = self.draft(event, expected)
        fresh = result["offer"]
        self.assertEqual((fresh["total"], fresh["currency"]), ("15000.00", "KGS"))
        self.assertEqual({key: fresh["calculation"][key] for key in expected}, expected)
        self.approve(child, fresh)

    def test_sport_switch_to_membership_invalidates_session_and_prices_three(self):
        self.open("sport")
        self.submit(LESSON)
        self.assertEqual(self.old["total"], "1000.00")
        event = self.change(kind="membership", participants=3)
        child, result = self.draft(event, dict(service="yoga", kind="membership", participants=3))
        fresh = result["offer"]
        self.assertEqual((fresh["rate_id"], fresh["total"]), ("yoga-membership", "9000.00"))
        self.assertIsNone(fresh["calculation"]["session"])
        self.assertEqual(fresh["calculation"]["quantity"], 3)
        self.approve(child, fresh)

    def test_sport_class_needs_new_session_before_pricing(self):
        self.open("sport")
        passes = dict(service="yoga", kind="membership", participants=2)
        self.submit(passes)
        child, result = self.draft(self.change(kind="class"), passes | {"kind": "class"})
        self.assertEqual(result["missing"], ["session_id"])
        self.assertNotIn("offer", result)
        fresh = self.send(command("quote", case_id=child, fields={"session_id": "slot-1"}))["offer"]
        self.assertEqual(fresh["total"], "1000.00")
        self.approve(child, fresh)

    def test_sport_unavailable_seats_do_not_reuse_accepted_offer(self):
        self.open("sport")
        self.submit(LESSON)
        child, result = self.draft(self.change(participants=5), LESSON | {"participants": 5})
        self.assertEqual(result["reason"], "no_match")
        self.assertFalse(Offer.objects.filter(case_id=child).exists())
        self.send(accept(self.old) | {"case_id": child}, 409)
        self.assertEqual(self.evidence(), self.before)

    def test_return_to_original_party_rolls_back_replacement_consent(self):
        self.open("sport")
        self.submit(LESSON)
        child, _ = self.draft(self.change(participants=3), LESSON | {"participants": 3})
        restored = self.send(command("quote", case_id=child, fields={"participants": 2}))["offer"]
        self.assertNotEqual(restored["id"], self.old["id"])
        self.assertEqual(restored["calculation"], self.old["calculation"])
        before = self.read(child)
        attempt = accept(restored) | {"case_id": child, "fields": {"contact": "new@example.invalid"}}
        self.assertEqual(self.send(attempt, 409)["error"], "unchanged_request")
        self.assertEqual(self.read(child), before)
        self.assertFalse(Operation.objects.filter(case_id=child).exists())
        self.assertFalse(CaseEvent.objects.filter(case_id=child, kind="consent").exists())
        self.assertEqual(self.read(self.original)["aftercare"]["state"], "draft")
        self.assertEqual(self.evidence(), self.before)

    def test_rate_only_change_uses_current_retreat_entitlement(self):
        self.submit(RETREAT)
        self.assertEqual((self.old["rate_id"], self.old["total"]), ("rate-a", "10000.00"))
        self.send(command("grant", case_id=self.original, entitlement="retreat-2027",
                          enabled=True, reason="Проверен учебный список участников"), client=self.admin)
        child, result = self.draft(self.change() | {"rate_id": "retreat-pass"}, RETREAT)
        fresh = result["offer"]
        self.assertEqual((fresh["rate_id"], fresh["total"]), ("retreat-pass", "8000.00"))
        evidence = Offer.objects.get(pk=fresh["id"]).evidence
        self.assertEqual(evidence["grant"], "retreat-2027")
        self.assertEqual(evidence["selection"]["id"], "retreat-pass")
        self.approve(child, fresh)

    def test_changed_price_between_consent_and_admin_review_blocks_approval(self):
        self.submit(STAY)
        event = self.change(check_out="2027-03-08")
        child, result = self.draft(event, STAY | event["fields"])
        self.approve(child, result["offer"])
        pending = self.read(self.original)["aftercare"]
        self.assertEqual(pending["revision"], 2)
        config = self.admin.get(HOTEL).json()["config"]
        config["catalog"]["rate-a"]["nightly"] = "5100.00"
        self.configure(config)
        decision = command("approve", offer_id=self.old["id"], expected_revision=2,
                           reason="Проверка суммы после обновления каталога")
        response = post(self.admin, f"{BASE}/cases/{self.original}/aftercare", decision)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()["error"], "recheck_required")
        self.assertEqual(self.read(self.original)["aftercare"], pending)
        self.assertEqual(self.evidence(), self.before)
        self.assertEqual(Operation.objects.filter(kind="request").count(), 2)
        self.assertFalse(Operation.objects.exclude(kind="request").exists())

    def test_new_catalogue_after_expiry_changes_price_only_on_replacement(self):
        self.submit(STAY)
        self.now.return_value = NOW + timedelta(hours=1)
        config = self.admin.get(HOTEL).json()["config"]
        config["catalog"]["rate-a"]["nightly"] = "5100.00"
        self.configure(config)
        event = self.change(check_out="2027-03-08")
        child, result = self.draft(event, STAY | event["fields"])
        fresh = result["offer"]
        self.assertEqual(fresh["total"], "15300.00")
        self.assertNotEqual(Offer.objects.get(pk=fresh["id"]).evidence["version"],
                            Offer.objects.get(pk=self.old["id"]).evidence["version"])
        self.approve(child, fresh)

    def test_submission_details_require_fresh_input_even_with_same_customer(self):
        config = self.admin.get(HOTEL).json()["config"]
        config["profile"]["fields"].append(dict(id="custom_note", type="text", title="Заметка",
                                                 max_length=40, required=["request"]))
        self.configure(config)
        self.open()
        self.submit(STAY, custom_note="synthetic-original")
        event = self.change(check_out="2027-03-08")
        child, result = self.draft(event, STAY | event["fields"])
        self.assertEqual(set(result["missing"]), {"contact", "custom_note"})
        self.send(accept(result["offer"]) | {"case_id": child}, 400)
        self.assertNotIn("synthetic-original", str(self.read(child)))
        self.assertEqual(self.evidence(), self.before)

    def test_retry_and_case_selection_cannot_cross_two_identical_stays(self):
        self.submit(STAY)
        other = self.send(command("new_case"))["case_id"]
        sibling = self.send(command("quote", case_id=other, fields=STAY))["offer"]
        self.send(accept(sibling) | {"case_id": other})
        untouched = self.read(other)
        event = self.change(check_out="2027-03-08")
        self.send(event | {"offer_id": sibling["id"]}, 409)
        self.send(event | {"expected_revision": 1}, 409)
        child, result = self.draft(event, STAY | event["fields"])
        counts = (Case.objects.count(), Offer.objects.count(), Message.objects.count())
        self.assertTrue(self.send(event)["duplicate"])
        self.send(event | {"case_id": other, "offer_id": sibling["id"]}, 409)
        self.send(event | {"fields": {"check_out": "2027-03-09"}}, 409)
        self.assertEqual(self.send(accept(result["offer"]), 409)["error"], "case_required")
        self.assertEqual(counts, (Case.objects.count(), Offer.objects.count(), Message.objects.count()))
        self.approve(child, result["offer"])
        self.assertEqual(self.read(other), untouched)

    def test_invalid_change_cannot_leave_partial_case_or_consume_event(self):
        self.submit(STAY)
        event = self.change(check_out="2027-03-08")
        for invalid in ({"adults": True}, {"rooms": -1}, {"discount": 10}, {"participants": 2},
                        {"check_out": "2027-03-04"}, {"contact": "other@example.invalid"}):
            with self.subTest(fields=invalid):
                self.send(event | {"fields": invalid}, 400)
                self.assertEqual((Case.objects.count(), Offer.objects.count()), (1, 1))
                self.assertEqual(self.evidence(), self.before)
        self.draft(event, STAY | event["fields"])
