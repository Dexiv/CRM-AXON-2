"""3.1.4, 3.2.3 and 3.2.6. A CRM outcome is not a reservation or a customer reply."""
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase, override_settings

from .models import Case, CaseEvent, DealTransition, Message, Offer, Operation, Submission
from .test_api import BASE, Lab, NOW, STAY, accept, command, post


def pipeline(fields, when=None):
    def edge(source, target, evidence="none", reason=False):
        return {"from": source, "to": target, "roles": ["employee", "admin"], "fields": [],
                "evidence": evidence, "reason_required": reason}

    review = edge("lead", "reviewing")
    review["fields"] = fields
    if when is not None:
        review["when"] = when
    return {
        "initial": "lead",
        "stages": [
            {"id": "lead", "title": "Обращение", "kind": "open"},
            {"id": "reviewing", "title": "Проверка", "kind": "open"},
            {"id": "processed", "title": "Обработано", "kind": "completed"},
            {"id": "declined", "title": "Отказ", "kind": "lost"},
        ],
        "transitions": [review, edge("reviewing", "processed", "submitted"),
                        edge("lead", "declined", reason=True), edge("reviewing", "declined", reason=True)],
    }


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DealEvidenceTests(Lab, TestCase):
    def prepare(self, code="hotel", fields=("adults", "rooms"), when=None):
        url = f"{BASE}/profiles/{code}"
        if code == "general":
            created = post(self.admin, url, dict(action="create", revision=0, template="general"))
            self.assertEqual(created.status_code, 200, created.content)
        draft = self.admin.get(url).json()
        draft["config"]["pipeline"] = pipeline(list(fields), when)
        revision = draft["revision"]
        for data in [dict(action="save", revision=revision, config=draft["config"]),
                     dict(action="publish", revision=revision + 1)]:
            response = post(self.admin, url, data)
            self.assertEqual(response.status_code, 200, response.content)
        self.open(code)
        self.case_id = self.guest.get(self.path).json()["case_id"]
        return self.case_id

    def move(self, target, *, case_id=None, allowed=True, corrupt=False):
        case_id = case_id or self.case_id
        url = f"{BASE}/cases/{case_id}/deal"
        history = DealTransition.objects.filter(case_id=case_id)
        count = history.count()
        case = Case.objects.get(pk=case_id)
        before = (Message.objects.count(), CaseEvent.objects.count(), Operation.objects.count())
        view = self.admin.get(url)
        if corrupt and view.status_code == 409:
            self.assertFalse(allowed)
        else:
            self.assertEqual(view.status_code, 200, view.content)
            state = view.json()
            self.assertEqual((state["revision"], state["case_revision"]), (count, case.revision))
            self.assertEqual(target in {edge["to"] for edge in state["available"]}, allowed, state)
        body = dict(event_id=str(uuid4()), to=target, expected_revision=count,
                    expected_case_revision=case.revision)
        if target == "declined":
            body["reason"] = "Клиент отказался"
        result = post(self.admin, url, body)
        self.assertEqual(result.status_code, 200 if allowed else 409, result.content)
        self.assertEqual(history.count(), count + int(allowed))
        self.assertEqual(before, (Message.objects.count(), CaseEvent.objects.count(), Operation.objects.count()))
        current = Case.objects.get(pk=case_id)
        self.assertEqual((current.stage, current.revision, current.fields), (case.stage, case.revision, case.fields))
        if allowed:
            self.assertEqual((result.json()["stage"], result.json()["revision"]), (target, count + 1))
            return history.get(revision=count + 1)

    def test_hotel_requires_current_fields_then_consent_on_that_case(self):
        first = self.prepare()
        second = self.send(command("new_case"))["case_id"]
        self.send(command("quote", case_id=first, fields={"adults": 2}))
        self.move("reviewing", allowed=False)
        offers = {}
        for case_id in (first, second):
            offers[case_id] = self.send(command("quote", case_id=case_id, fields=STAY))["offer"]
            self.move("reviewing", case_id=case_id)
        self.assertEqual(offers[first]["total"], offers[second]["total"])
        accepted = self.send({**accept(offers[first]), "case_id": first})
        self.send(command("handoff", case_id=second))
        self.send(command("take", case_id=first), client=self.admin)
        self.now.return_value = NOW + timedelta(hours=1)
        # The first request remains registered after handoff and quote expiry.
        self.move("processed", case_id=second, allowed=False)
        record = self.move("processed")
        self.assertIn(accepted["operation"], str(record.evidence))
        self.assertNotIn("lab@example.invalid", str(record.evidence))
        self.assertEqual(Operation.objects.get().kind, "request")

    def test_sport_choice_gate_uses_latest_kind_even_when_both_products_are_valid(self):
        self.prepare("sport", ["participants"], {"field": "kind", "equals": "class"})
        self.issue({"kind": "membership", "service": "yoga", "participants": 2})
        self.move("reviewing", allowed=False)
        lesson = self.issue({"kind": "class", "session_id": "slot-1"})
        self.move("reviewing")
        self.move("processed", allowed=False)
        accepted = self.send(accept(lesson))
        record = self.move("processed")
        self.assertIn(accepted["operation"], str(record.evidence))
        self.assertEqual(Operation.objects.get().offer_id, Offer.objects.get(pk=lesson["id"]).pk)

    def test_general_boolean_false_is_present_but_review_is_not_submission(self):
        self.prepare("general", ["subject", "callback"], {"field": "callback", "equals": False})
        self.move("reviewing", allowed=False)
        self.send(command("update", revision=0, fields={"subject": "Встреча", "callback": True}))
        self.move("reviewing", allowed=False)
        ready = self.send(command("update", revision=1, fields={"callback": False}))
        self.move("reviewing")
        self.move("processed", allowed=False)
        receipt = self.send(command("submit", revision=ready["revision"]))
        record = self.move("processed")
        self.assertIn(receipt["submission"], str(record.evidence))
        self.assertNotIn("Встреча", str(record.evidence))
        self.assertFalse(Operation.objects.exists())

    def test_general_preview_condition_and_late_submission_review(self):
        self.prepare("general", ["callback"], {"field": "callback", "equals": False})
        url = BASE + "/profiles/general"
        body = dict(action="test_pipeline", revision=self.admin.get(url).json()["revision"],
                    role="admin", stage="lead", submitted=False, unresolved=False)
        for value in (True, False):
            result = post(self.admin, url, dict(body, fields={"callback": value})).json()
            self.assertEqual("reviewing" in {edge["to"] for edge in result["available"]}, not value)
        self.move("declined")
        ready = self.send(command("update", revision=0, fields={"subject": "Вопрос", "callback": False}))
        self.send(command("submit", revision=ready["revision"]))
        status = self.admin.get(f"{BASE}/cases/{self.case_id}/deal").json()
        self.assertEqual(status["review_required"], "submission_after_loss")
        self.assertEqual(status["kind"], "lost")
        self.assertTrue(status["submission_verified"])

    def test_general_submission_without_submit_event_cannot_complete(self):
        self.prepare("general", ["subject"])
        fields = {"subject": "Встреча", "callback": False}
        self.send(command("update", revision=0, fields=fields))
        self.move("reviewing")
        Submission.objects.create(tenant=self.org, case_id=self.case_id, action_key="synthetic", snapshot=fields)
        self.move("processed", allowed=False, corrupt=True)

    def test_general_submit_with_mismatched_receipt_snapshot_cannot_complete(self):
        self.reject_bad_snapshot({"subject": "Другой запрос"})

    def test_general_snapshot_number_zero_does_not_prove_boolean_false(self):
        self.reject_bad_snapshot({"callback": 0})

    def reject_bad_snapshot(self, changes):
        self.prepare("general", ["subject"])
        ready = self.send(command("update", revision=0, fields={"subject": "Встреча", "callback": False}))
        self.move("reviewing")
        create = Submission.objects.create

        def inconsistent(**data):
            return create(**{**data, "snapshot": {**data["snapshot"], **changes}})

        # Simulate inconsistent imported data without disabling the immutable history trigger.
        with patch.object(Submission.objects, "create", side_effect=inconsistent):
            self.send(command("submit", revision=ready["revision"]))
        self.move("processed", allowed=False, corrupt=True)

    def test_hotel_operation_without_consent_cannot_complete_even_with_requested_stage(self):
        self.prepare()
        offer = self.issue()
        self.move("reviewing")
        Case.objects.filter(pk=self.case_id).update(stage="requested")
        Operation.objects.create(tenant=self.org, case_id=self.case_id, offer_id=offer["id"], kind="request",
                                 state="succeeded", receipt=self.case_id, action_key="synthetic")
        self.move("processed", allowed=False, corrupt=True)

    def test_hotel_consent_to_a_different_offer_on_same_case_is_insufficient(self):
        self.prepare()
        original = self.issue()
        replacement = self.issue()
        self.assertNotEqual(original["id"], replacement["id"])
        self.move("reviewing")
        create = Operation.objects.create

        def mismatched(**data):
            return create(**{**data, "offer": Offer.objects.get(pk=original["id"])})

        with patch.object(Operation.objects, "create", side_effect=mismatched):
            self.send(accept(replacement))
        self.move("processed", allowed=False, corrupt=True)

    def test_unknown_or_pending_operation_blocks_both_outcomes_until_reconciled(self):
        self.prepare()
        offer = self.issue()
        self.send(accept(offer))
        self.send(command("handoff"))
        self.send(command("take"), client=self.admin)
        self.move("reviewing")
        reservation = Operation.objects.create(tenant=self.org, case_id=self.case_id, offer_id=offer["id"],
                                               kind="reserve", state="pending", action_key="synthetic")
        for state in ("pending", "unknown"):
            if state == "unknown":
                reservation.state = state
                reservation.save(update_fields=["state"])
            for target in ("processed", "declined"):
                with self.subTest(state=state, target=target):
                    self.move(target, allowed=False)
        reservation.state = "failed"
        reservation.save(update_fields=["state"])
        self.move("processed")
