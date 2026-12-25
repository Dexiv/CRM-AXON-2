"""AXON 0.5 local journeys. Synthetic API requests and real PostgreSQL state.

Independent of the acceptance bank. The catalogue, FAQ and clock are fixtures.
No external model, live inventory, messenger or reservation is exercised.
"""
from datetime import timedelta
from decimal import Decimal
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import (Audit, Case, CaseEvent, ChannelDelivery, Message, Offer, Operation, Submission)
from .test_api import HOTEL, Lab, NOW, accept, command, post
from .test_intake import General


class Journey:
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": ""}))
        self.remote = self.enterContext(patch.object(openai_provider, "_post", side_effect=AssertionError))
        self.offers = set()
        self.requests = self.submissions = 0
        super().setUp()

    def tearDown(self):
        # Account for every side effect, including those outside the expected case.
        self.remote.assert_not_called()
        self.assertFalse(ChannelDelivery.objects.exists())
        self.assertEqual({str(pk) for pk in Offer.objects.values_list("pk", flat=True)}, self.offers)
        self.assertEqual(Operation.objects.count(), self.requests)
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), self.requests)
        self.assertEqual(Submission.objects.count(), self.submissions)
        super().tearDown()

    def say(self, text):
        result = self.send(command("message", text=text))
        self.assertFalse(result["interpreting"])
        return result

    def read(self):
        result = self.guest.get(self.path)
        self.assertEqual(result.status_code, 200, result.content)
        data = result.json()
        case = Case.objects.get(tenant=self.org, conversation_id=self.path.rsplit("/", 1)[1])
        self.assertIsNone(case.conversation.pending_input)
        self.assertEqual((data["stage"], data["fields"], data["revision"], data["mode"]),
                         (case.stage, case.fields, case.revision, case.conversation.mode))
        self.assertEqual(case.revision, CaseEvent.objects.filter(case=case).count())
        return data


@override_settings(AXON_FIXTURES=True)
class SalesJourneys(Journey, Lab, TestCase):
    def quote(self, result, rate, amount, unit, quantity, terms):
        offer = result["offer"]
        self.assertNotIn(offer["id"], self.offers)
        self.offers.add(offer["id"])
        row = Offer.objects.get(pk=offer["id"], case_id=result["case_id"])
        total = Decimal(amount) * quantity
        self.assertEqual((offer["rate_id"], row.evidence["rate_id"]), (rate, rate))
        self.assertEqual((row.total, row.currency, offer["total"], offer["currency"]),
                         (total, "KGS", f"{total:.2f}", "KGS"))
        self.assertTrue(offer["simulation"])
        self.assertEqual(row.evidence["source"], "fixture")
        basis = row.evidence["calculation"]
        self.assertEqual((basis["unit"], basis["quantity"], Decimal(basis["amount"])), (unit, quantity, Decimal(amount)))
        self.assertEqual(offer["calculation"], basis)
        self.assertIn(terms, row.evidence["item"]["terms"])
        self.assertIn(terms, result["reply"])
        visible_total = f"{total:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00")
        self.assertIn(f"Итого {visible_total} KGS.", result["reply"])
        self.assertEqual(self.read()["offer"]["id"], offer["id"])
        self.assertFalse(Operation.objects.exists())
        return offer

    def request_once(self, offer):
        event = accept(offer)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(result["stage"], "requested")
        self.assertIn("рассмотрение", result["reply"])
        self.assertIn("пока нет", result["reply"])
        operation = Operation.objects.get(case_id=result["case_id"])
        self.assertEqual((operation.kind, operation.state, str(operation.offer_id), str(operation.id)),
                         ("request", "succeeded", offer["id"], result["operation"]))
        consent = CaseEvent.objects.get(case=operation.case, kind="consent")
        self.assertEqual(consent.payload, {"offer_id": offer["id"]})
        self.assertEqual(self.read()["fields"]["contact"], event["fields"]["contact"])
        self.requests = 1

    def test_hotel_faq_during_date_selection_then_request(self):
        entry = {"key": "parking", "questions": ["Где парковка?"], "answer": "Парковка у северного входа.",
                 "source": "Учебная схема территории", "valid_from": "2026-12-10", "valid_until": "2027-04-30"}
        published = post(self.admin, HOTEL + "/knowledge",
                         {"action": "publish", "revision": 0, "entries": [entry]})
        self.assertEqual(published.status_code, 200, published.content)
        self.say("Твин, двое взрослых, один номер, без детей")
        self.assertIn("год", self.say("С 13 по 15 марта")["reply"])
        before = self.read()
        self.assertNotIn("check_in", before["fields"])
        answer = self.say("Где парковка?")
        self.assertEqual(answer["reply"], entry["answer"])
        self.assertEqual(answer["knowledge"], {"number": 1, "key": "parking"})
        self.assertNotIn(entry["source"], str(answer))
        self.assertEqual(self.read()["revision"], before["revision"])
        # March 15 is closed for the night but valid as departure.
        offer = self.quote(self.say("2027"), "rate-a", "5000", "night", 2, "За номер за ночь")
        self.assertEqual(self.read()["fields"], {"adults": 2, "rooms": 1, "children_ages": "none",
                                                "category": "Twin", "check_in": "2027-03-13",
                                                "check_out": "2027-03-15"})
        self.assertEqual(self.say("Не надо оператора")["mode"], "auto")
        self.request_once(offer)
        self.assertEqual(Audit.objects.filter(topic="case.command", payload__knowledge__key="parking").count(), 1)

    def test_changed_dates_cancel_previous_quote_even_before_the_year_is_known(self):
        self.say("Двое взрослых, один номер, без детей")
        original = self.quote(self.say("С 10 марта 2027 по 12 марта 2027"), "rate-a", "5000", "night", 2,
                              "два взрослых")
        self.assertIn("год", self.say("14–16 марта")["reply"])
        self.assertIsNone(self.read()["offer"])
        self.send(accept(original), 409)
        self.assertEqual(self.read()["fields"], {"adults": 2, "rooms": 1, "children_ages": "none"})
        self.assertEqual(self.say("2027")["reason"], "no_match")
        self.assertIsNone(self.read()["offer"])
        current = self.quote(self.say("Исправьте Выезд на 2027-03-15"), "rate-a", "5000", "night", 1,
                             "два взрослых")
        self.send(accept(original), 409)
        self.assertNotIn("contact", self.read()["fields"])
        self.request_once(current)

    def test_package_terms_and_amount_change_together(self):
        self.say("Заезд: 2026-12-31; Выезд: 2027-01-03")
        blocked = self.say("Один номер, два взрослых, без детей")
        self.assertEqual(blocked["reason"], "package_dates")
        self.assertIsNone(self.read()["offer"])
        two = self.quote(self.say("Выезд: 2027-01-02"), "ny-package", "20000", "package", 1,
                         "обед и ужин 1 января")
        one = self.quote(self.say("Выезд: 2027-01-01"), "ny-package", "12000", "package", 1,
                         "банкет и бранч")
        self.assertNotIn("ужин", one["terms"])
        self.assertEqual(one["calculation"]["nights"], 1)
        self.send(accept(two), 409)
        self.request_once(one)

    def test_no_negotiation_automatic_or_staff_side_effects_after_handoff(self):
        self.say("С 11 февраля 2027 по 12 февраля 2027")
        old = self.quote(self.say("Нужен один номер, два взрослых, без детей"), "rate-a",
                         "5000", "night", 1, "За номер за ночь")
        self.assertEqual(self.say("Сделайте скидку 20%, договорились?")["mode"], "waiting")
        self.assertIsNone(self.read()["offer"])
        self.send(accept(old), 409)
        self.send(command("take"), client=self.admin)
        self.assertNotIn("reply", self.say("Теперь трое взрослых"))
        self.send(command("reply", text="Уточню состав группы."), client=self.admin)
        state = self.read()
        self.assertEqual((state["mode"], state["fields"]["adults"]), ("human", 2))
        self.assertEqual([m["author"] for m in state["messages"]][-4:], ["system", "system", "client", "employee"])
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)
        self.assertFalse(Message.objects.filter(author="assistant", body__contains="%").exists())

    def test_class_capacity_and_word_correction(self):
        self.open("sport")
        self.assertEqual(self.say("Запишите на занятие по йоге, нас пять")["missing"], ["session_id"])
        self.assertEqual(self.say("Код занятия: slot-1")["reason"], "no_match")
        self.assertIsNone(self.read()["offer"])
        first = self.quote(self.say("Теперь трое участников"), "yoga-class", "500",
                           "participant", 3, "Одно занятие на участника")
        final = self.quote(self.say("Исправьте Число участников на два"), "yoga-class", "500",
                           "participant", 2, "Одно занятие на участника")
        self.assertEqual(self.read()["fields"], {"service": "yoga", "kind": "class",
                                                "participants": 2, "session_id": "slot-1"})
        self.send(accept(first), 409)
        self.request_once(final)

    def test_change_to_membership_drops_slot_and_expiry_blocks_consent(self):
        self.open("sport")
        self.say("Йога, занятие, два участника")
        first = self.quote(self.say("Код занятия: slot-1"), "yoga-class", "500",
                           "participant", 2, "Одно занятие на участника")
        membership = self.quote(self.say("Нужен абонемент"), "yoga-membership", "3000",
                                "participant", 2, "8 занятий на участника")
        self.assertNotIn("session_id", self.read()["fields"])
        self.assertIsNone(membership["calculation"]["session"])
        self.send(accept(first), 409)
        self.now.return_value = NOW + timedelta(minutes=5)
        self.assertIsNone(self.read()["offer"])
        self.send(accept(membership), 409)
        self.assertNotIn("contact", self.read()["fields"])
        self.assertEqual(self.say("Соедините с менеджером, не могу оформить")["mode"], "waiting")
        self.assertEqual(CaseEvent.objects.get(kind="handoff").payload["reason"], "human_requested")


@override_settings(AXON_FIXTURES=False)
class IntakeJourneys(Journey, General, TestCase):
    def test_callback_cancelled_before_submission(self):
        self.say("Тема: Перенос доставки")
        self.assertEqual(self.say("да")["missing"], ["phone"])
        private = self.say("Телефон: учебный")
        self.assertNotIn("phone", self.read()["fields"])
        previous = self.send(command("update", revision=private["revision"], fields={"phone": "demo"}))
        corrected = self.say("Исправьте Перезвонить на нет")
        expected = {"subject": "Перенос доставки", "callback": False}
        self.assertEqual(self.read()["fields"], expected)
        self.send(command("submit", revision=previous["revision"]), 409)
        self.assertFalse(Submission.objects.exists())
        event = command("submit", revision=corrected["revision"])
        receipt = self.send(event)["submission"]
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(Submission.objects.get(pk=receipt).snapshot, expected)
        self.assertEqual(self.read()["stage"], "submitted")
        self.submissions = 1

    def test_declined_handoff_preserves_topic_and_continues_to_review(self):
        self.say("Тема: Гравировка")
        self.assertEqual(self.say("Я ещё думаю")["mode"], "auto")
        self.assertEqual(self.say("Не надо оператора")["mode"], "auto")
        review = self.say("нет")
        self.assertEqual(review["stage"], "review")
        self.assertEqual(self.read()["fields"], {"subject": "Гравировка", "callback": False})
        self.assertFalse(CaseEvent.objects.filter(kind="handoff").exists())
        self.assertNotIn("submission", review)
