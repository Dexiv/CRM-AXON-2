"""3.2.1, 3.2.3–6. A hotel estimate must use one verified stay and fresh consent."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_refusal30 as flow
from .core import openai_provider
from .models import CaseEvent, Offer, Operation
from .test_api import HOTEL, Lab, accept, command
from .test_context29 import wire
from .test_model_transport import answer, change, response


STAY = dict(check_in="2027-03-05", check_out="2027-03-07", adults=2, rooms=1, children_ages="none")


def dates(start, end, evidence=None):
    return answer(changes=[change("check_in", start, evidence or start),
                           change("check_out", end, evidence or end)])


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class HotelPeriod(Lab, TestCase):
    case = flow.RefusalFlow.case
    turn = flow.RefusalFlow.turn
    guide = flow.RefusalFlow.guide

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="synthetic"))
        self.http = self.enterContext(patch.object(openai_provider, "_post"))
        config = self.admin.get(HOTEL).json()["config"]
        config["assistant"]["guides"] = {
            "children_ages": dict(scope="Возраст детей", answers={"ru": "Укажите полные годы."})}
        self.configure(config)
        self.open()

    def test_year_after_consultation_then_same_price_for_different_dates(self):
        period = "С 05.03 по 07.03"
        self.turn(period, answer("clarify", [], "check_in"))
        self.guide()
        first = dates(STAY["check_in"], STAY["check_out"], "2027")
        self.turn("2027", first, first)
        for call in self.http.call_args_list:
            self.assertEqual(wire(call)["clarification"], {"asked": "check_in", "text": period})
        party = answer(changes=[change("adults", "2", "Два взрослых"),
                                change("children_ages", "none", "без детей"),
                                change("rooms", "1", "один номер")])
        old = self.turn("Два взрослых, без детей, один номер", party, party)["offer"]
        self.assertEqual(self.case().fields, STAY)
        revised = dates("2027-03-10", "2027-03-12")
        fresh = self.turn("Перенесите на 2027-03-10 — 2027-03-12", revised, revised)["offer"]
        self.assertEqual((old["total"], fresh["total"]), ("10000.00", "10000.00"))
        self.assertNotEqual(old["id"], fresh["id"])
        expected = STAY | dict(check_in="2027-03-10", check_out="2027-03-12")
        self.assertEqual(self.case().fields, expected)
        self.assertEqual({k: fresh["calculation"][k] for k in expected}, expected)
        self.assertEqual(self.guest.get(self.path).json()["offer"], fresh)
        self.send(accept(old), 409)
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        submit = accept(fresh)
        submitted = self.send(submit)
        self.assertEqual(submitted["stage"], "requested")
        self.assertIn("Подтверждения бронирования пока нет", submitted["reply"])
        self.assertTrue(self.send(submit)["duplicate"])
        self.assertEqual(str(Operation.objects.get(kind="request").offer_id), fresh["id"])
        self.assertEqual(CaseEvent.objects.get(kind="consent").payload["offer_id"], fresh["id"])

    def test_later_arrival_requires_new_checkout_before_repricing(self):
        old = self.issue(STAY)
        moved = answer(changes=[change("check_in", "2027-03-10", "2027-03-10")])
        result = self.turn("Заезд переносим на 2027-03-10", moved, moved)
        self.assertEqual(result["missing"], ["check_out"])
        self.assertNotIn("check_out", self.case().fields)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(old), 409)
        out = answer(changes=[change("check_out", "2027-03-13", "2027-03-13")])
        fresh = self.turn("2027-03-13", out)["offer"]
        self.assertEqual(wire(self.http.call_args)["asked"], ["check_out"])
        self.assertEqual((fresh["total"], fresh["calculation"]["nights"]), ("15000.00", 3))
        self.assertFalse(Operation.objects.exists())

    def no_stale_quote(self, old, text, incomplete):
        # Both readings omit the same calendar evidence. Repetition cannot make
        # a previous stay the basis of a new price.
        self.http.return_value = response(incomplete)
        event = command("message", text=text)
        result = self.send(event)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertNotIn("offer", result)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(old), 409)
        self.assertEqual(Offer.objects.count(), 1)
        self.assertFalse(Operation.objects.exists())

    def test_category_and_unresolved_new_period_do_not_reprice_old_stay(self):
        self.no_stale_quote(self.issue(STAY), "Нужен Twin. Переносим на 10–12 марта.",
                            answer(changes=[change("category", "Twin", "Twin")]))
        self.assertEqual(self.case().fields, STAY | {"category": "Twin"})
        self.assertNotIn("offer", self.send(command("quote")))
        self.assertNotIn("offer", self.send(command("quote", fields={"check_in": "2027-03-10"})))
        self.assertFalse(Operation.objects.exists())

    def test_omitted_new_departure_cannot_be_replaced_by_old_one(self):
        self.no_stale_quote(self.issue(STAY), "Пересчитайте с 2027-03-04 по 2027-03-09",
                            answer(changes=[change("check_in", "2027-03-04", "2027-03-04")]))

    def test_lone_day_in_category_change_cannot_preserve_the_old_quote(self):
        self.no_stale_quote(self.issue(STAY), "Нужен Twin, выезд переносим на 9 марта 2027",
                            answer(changes=[change("category", "Twin", "Twin")]))
        self.assertEqual(set(self.case().focus["recheck"]), {"check_in","check_out"})
        refreshed = self.issue({"check_in":"2027-03-05","check_out":"2027-03-09"})
        self.assertEqual(refreshed["total"], "20000.00")
        self.assertFalse(Operation.objects.exists())

    def test_wide_category_quote_cannot_hide_new_dates(self):
        text = "Нужен Twin. Переносим на 10–12 марта."
        self.no_stale_quote(self.issue(STAY), text, answer(changes=[change("category", "Twin", text)]))

    def test_textual_month_with_only_one_extracted_day_cannot_reprice(self):
        self.no_stale_quote(self.issue(STAY), "Пересчитайте с 4 по 9 марта 2027",
                            answer(changes=[change("check_in", "2027-03-04", "4")]))

    def test_incomplete_period_after_quote_needs_year_before_new_offer(self):
        old = self.issue(STAY)
        period = "Лучше с 10.03 по 13.03"
        result = self.turn(period, answer("clarify", []), answer("range", []))
        review = wire(self.http.call_args)
        self.assertEqual(set(review), {"text", "fields"})
        self.assertEqual({f["id"] for f in review["fields"]}, {"check_in", "check_out"})
        self.assertEqual(set(result["missing"]), {"check_in", "check_out"})
        self.assertEqual(self.case().fields, STAY)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(old), 409)
        revised = dates("2027-03-10", "2027-03-13", "2027")
        fresh = self.turn("2027", revised, revised)["offer"]
        for call in self.http.call_args_list:
            data = wire(call)
            self.assertEqual(data["clarification"]["text"], period)
            self.assertTrue({"check_in", "check_out"}.isdisjoint(data["facts"]))
        self.assertEqual(fresh["total"], "15000.00")
        self.assertEqual(self.case().fields, STAY | dict(check_in="2027-03-10", check_out="2027-03-13"))
        self.assertFalse(Operation.objects.exists())

    def test_pause_and_partial_form_do_not_resurrect_previous_dates(self):
        old = self.issue(STAY)
        self.turn("Переносим на 4–9 марта", answer("clarify", []), answer("range", []))
        self.turn("Секунду, уточню", answer("pause", []))
        self.assertEqual(set(self.case().focus["recheck"]), {"check_in", "check_out"})
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        for patch, missing in (({"category": "Twin"}, {"check_in", "check_out"}),
                               ({"check_in": "2027-03-04"}, {"check_out"})):
            result = self.send(command("quote", fields=patch))
            self.assertEqual(set(result["missing"]), missing)
            self.assertEqual(set(self.case().focus["recheck"]), missing)
            self.assertIsNone(self.guest.get(self.path).json()["offer"])
            self.send(accept(old), 409)
            self.assertEqual(Offer.objects.count(), 1)
        fresh = self.issue({"check_out": "2027-03-09"})
        self.assertEqual((fresh["total"], fresh["calculation"]["nights"]), ("25000.00", 5))
        self.assertFalse(Operation.objects.exists())

    def test_late_year_cannot_restore_a_period_after_a_pause(self):
        old = self.issue(STAY)
        self.turn("Переносим на 4–9 марта", answer("clarify", []), answer("range", []))
        self.now.return_value += timedelta(seconds=899)
        self.turn("Ещё минутку", answer("pause", []))
        self.now.return_value += timedelta(seconds=1)
        guessed = dates("2027-03-04", "2027-03-09", "2027")
        self.http.reset_mock()
        self.http.side_effect = None
        self.http.return_value = response(guessed)
        result = self.send(command("message", text="2027"))
        self.assertNotIn("offer", result)
        self.assertNotIn("clarification", wire(self.http.call_args_list[0]))
        self.assertEqual(self.case().fields, STAY)
        self.send(accept(old), 409)
        self.assertEqual(Offer.objects.count(), 1)
        self.assertFalse(Operation.objects.exists())

    def test_period_reviewer_cannot_write_invented_dates(self):
        old = self.issue(STAY)
        injected = dates("2027-03-04", "2027-03-09") | {"intent": "range"}
        self.http.side_effect = [response(answer("clarify", [])), response(injected)]
        result = self.send(command("message", text="Переносим на 4–9 марта"))
        self.assertEqual(self.http.call_count, 2)
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(self.case().fields, STAY)
        self.send(accept(old), 409)
        self.assertEqual(Offer.objects.count(), 1)
        self.assertFalse(Operation.objects.exists())
