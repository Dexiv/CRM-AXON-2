"""Guest-facing regressions, with deterministic model responses and no network."""
import json
import os
from datetime import timedelta
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from .core import model_transport, openai_provider
from .models import Case, Offer, Operation
from .test_api import HOTEL, Lab, STAY, accept, command
from .test_knowledge import ENTRY, Editor
from .test_prompt_flow import proposal


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class GuestReadiness(Editor, Lab, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"AXON_MODEL_ORGS": str(self.org.pk),
            "AXON_OPENAI_MODEL": "synthetic", "AXON_OPENAI_API_KEY": "synthetic"}))
        self.transport = self.enterContext(patch.object(openai_provider, "_post"))

    def test_local_date_format_reaches_extraction_without_allowing_phone_numbers(self):
        for sep in (".", "/"):
            with self.subTest(sep=sep):
                start, end = (f"{d}{sep}02{sep}2027" for d in (10, 12))
                self.transport.return_value = proposal(("check_in", "2027-02-10", start),
                                                       ("check_out", "2027-02-12", end))
                result = self.send(command("message", text=f"С {start} по {end}"))
                self.assertEqual(result["mode"], "auto")
                self.assertEqual(self.guest.get(self.path).json()["fields"],
                                 {"check_in": "2027-02-10", "check_out": "2027-02-12"})
            self.open()
        calls = self.transport.call_count
        for text in ("Звоните +000 10.02.2027", "10.02.2027, номер +000 (000) 000 000"):
            self.assertEqual(self.send(command("message", text=text))["mode"], "waiting")
            self.assertEqual(self.transport.call_count, calls)
            self.open()

    def test_arrival_prompt_before_any_dates(self):
        self.transport.return_value = proposal(("rooms", "1", "один номер"), ("category", "Twin", "Twin"),
                                               ("adults", "2", "двух взрослых"), ("children_ages", "none", "без детей"))
        result = self.ask("Добрый день! Нужен один номер Twin для двух взрослых, без детей.")
        self.assertEqual(result["reply"], "Когда планируете заехать?")
        case = Case.objects.get()
        self.assertEqual(case.focus["question"]["key"], "check_in")
        self.assertNotIn("clarification", case.focus["question"])
        self.assertEqual(case.fields, dict(rooms=1, category="Twin", adults=2, children_ages="none"))

    def test_only_an_unfinished_date_gets_the_year_prompt(self):
        self.transport.return_value = proposal(intent="clarify", ask="check_in")
        self.assertEqual(self.ask("Планируем поездку.")["reply"], "Когда планируете заехать?")
        self.open()
        self.assertEqual(self.ask("С 08.02 по 11.02")["reply"], "Какой год вы имеете в виду?")

    def test_custom_date_question_keeps_its_own_intro(self):
        config = self.admin.get(HOTEL).json()["config"]
        custom = "У нас заезд с обеда. Когда планируете заехать?"
        config["assistant"]["questions"]["check_in"] = custom
        self.configure(config)
        self.open()
        self.assertEqual(self.send(command("quote"))["reply"], custom)
        self.transport.return_value = proposal(intent="clarify", ask="check_in")
        self.assertEqual(self.ask("С 10 по 12 февраля")["reply"], custom)

    def test_fallback_question_remembers_partial_dates_when_model_omits_ask(self):
        text = "С 10 по 12 февраля, 2 взрослых, без детей, один номер"
        self.transport.return_value = proposal(("rooms", "1", "один номер"), ("adults", "2", "2 взрослых"),
                                               ("children_ages", "none", "без детей"))
        first = self.send(command("message", text=text))
        self.assertEqual(first["mode"], "auto")
        self.assertIn("год", first["reply"])
        self.transport.return_value = proposal(("check_in", "2027-02-10", "2027"),
                                               ("check_out", "2027-02-12", "2027"))
        self.send(command("message", text="2027"))
        packet = json.loads(json.loads(self.transport.call_args_list[2].args[0])["input"])
        self.assertEqual(packet["asked"], ["check_in"])
        self.assertEqual(packet.get("clarification"), {"asked": "check_in", "text": text.replace("2 взрослых", "  взрослых")})
        self.assertEqual(Case.objects.get().fields["check_out"], "2027-02-12")
        self.assertFalse(Operation.objects.exists())

    def test_ordinary_automatic_question_does_not_replay_the_previous_message(self):
        self.send(command("quote", fields={k: STAY[k] for k in ("check_in", "check_out")}))
        self.transport.return_value = proposal(("rooms", "1", "один номер"))
        first = self.send(command("message", text="Хотим один номер возле лифта"))
        self.assertEqual(first["mode"], "auto")
        self.transport.return_value = proposal(("adults", "2", "2"))
        self.send(command("message", text="2"))
        packet = json.loads(json.loads(self.transport.call_args_list[-1].args[0])["input"])
        self.assertEqual(packet["asked"], ["adults"])
        self.assertNotIn("clarification", packet)
        self.assertNotIn("возле лифта", str(packet))

    def test_pending_period_survives_an_interleaved_answer_but_not_a_new_period(self):
        for correction in (False, True):
            self.open()
            self.transport.return_value = proposal(intent="clarify", ask="check_in")
            first = "С 08.02 по 11.02"
            self.ask(first)
            self.transport.return_value = proposal(("adults", "2", "2 взрослых"))
            next_text = "2 взрослых, перенесём на 15.02–17.02" if correction else "2 взрослых"
            self.ask(next_text)
            dates = ("15", "17") if correction else ("08", "11")
            self.transport.return_value = proposal(("check_in", "2027-02-" + dates[0], "2027"),
                                                   ("check_out", "2027-02-" + dates[1], "2027"))
            result = self.ask("2027")
            packet = json.loads(json.loads(self.transport.call_args.args[0])["input"])
            source = next_text.replace("2 взрослых", "  взрослых") if correction else first
            self.assertEqual(packet["clarification"]["text"], source)
            self.assertEqual(result["mode"], "auto")
            facts = self.guest.get(self.path).json()["fields"]
            self.assertEqual(facts, {"adults": 2, "check_in": "2027-02-" + dates[0],
                                    "check_out": "2027-02-" + dates[1]})

    def test_interleaved_fact_cannot_extend_original_period_lifetime(self):
        self.transport.return_value = proposal(intent="clarify", ask="check_in")
        self.ask("С 08.02 по 11.02")
        self.now.return_value += timedelta(minutes=14)
        self.transport.return_value = proposal(("adults", "2", "2 взрослых"))
        self.ask("2 взрослых")
        self.now.return_value += timedelta(minutes=1)
        self.transport.return_value = proposal(("check_in", "2027-02-08", "2027"))
        self.assertEqual(self.ask("2027")["mode"], "waiting")
        packet = json.loads(json.loads(self.transport.call_args.args[0])["input"])
        self.assertNotIn("clarification", packet)
        self.assertEqual(Case.objects.get().fields, {"adults": 2})

    def test_confirmed_quantity_is_not_a_calendar_day(self):
        self.transport.return_value = proposal(("adults", "2", "2 взрослых"))
        self.ask("2 взрослых")
        self.transport.return_value = proposal(("check_in", "2027-02-02", "2027"))
        self.assertEqual(self.ask("2027")["mode"], "waiting")
        self.assertEqual(Case.objects.get().fields, {"adults": 2})

    def test_mixed_period_cannot_reuse_the_party_size_as_a_day(self):
        self.transport.return_value = proposal(("adults", "2", "2 adults"))
        self.ask("2 adults, 10 to 15 February")
        self.transport.return_value = proposal(("check_in", "2027-02-02", "2027"),
                                               ("check_out", "2027-02-15", "2027"))
        self.assertEqual(self.ask("2027")["mode"], "waiting")
        self.assertEqual(Case.objects.get().fields, {"adults": 2})
        self.assertFalse(Offer.objects.exists())

    def test_corrected_list_is_one_replacement_and_keeps_known_fields(self):
        self.transport.return_value = proposal(("adults", "2", "2 взрослых"),
                                               ("children_ages", "4,9", "4 и 9"))
        self.assertEqual(self.ask("2 взрослых, детям 4 и 9 лет")["mode"], "auto")
        self.assertEqual(Case.objects.get().fields, {"adults": 2, "children_ages": "4,9"})
        self.transport.return_value = proposal(("children_ages", "9,9", "9 и 9"))
        self.ask("Поправка, обоим детям 9 и 9 лет")
        self.assertEqual(Case.objects.get().fields, {"adults": 2, "children_ages": "9,9"})
        self.assertEqual(self.transport.call_count, 4)
        self.assertFalse(Offer.objects.exists())

    def test_truncated_age_cannot_keep_or_replace_old_offer(self):
        previous = self.issue()
        self.transport.return_value = proposal(("children_ages", "7", "7"))
        self.assertEqual(self.ask("Теперь с нами ребёнок 17 лет")["mode"], "waiting")
        self.assertEqual(Case.objects.get().fields, STAY)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(previous), 409)
        self.assertFalse(Operation.objects.exists())

    def test_ten_turn_dialogue_keeps_facts_and_withdraws_obsolete_price(self):
        self.publish_faq()
        def say(text, *changes, intent="update", ask=""):
            def read(body, key):
                packet = json.loads(json.loads(body)["input"])
                return proposal(*changes, intent=intent, ask=ask if "missing" in packet else "")
            self.transport.side_effect = read
            result = self.ask(text)
            self.assertEqual(result["mode"], "auto")
            return result

        say("С 08.02 по 11.02", intent="clarify", ask="check_in")
        say("2 взрослых", ("adults", "2", "2 взрослых"))
        say("Минутку", intent="pause")
        say(ENTRY["questions"][0], intent="clarify")
        say("2027", ("check_in", "2027-02-08", "2027"), ("check_out", "2027-02-11", "2027"))
        say("Один номер", ("rooms", "1", "Один номер"))
        old = say("Без детей", ("children_ages", "none", "Без детей"))["offer"]
        say("Спасибо", intent="acknowledge")
        say("Сейчас уточню", intent="pause")
        new = say("Выезд переносим на 10.02.2027", ("check_out", "2027-02-10", "10.02.2027"))
        self.assertEqual((old["total"], new["offer"]["total"]), ("15000.00", "10000.00"))
        self.assertIn("Заезд 08.02.2027, выезд 10.02.2027", new["reply"])
        self.assertNotIn("11.02.2027", new["reply"])
        self.assertNotIn("2027-02-11", new["reply"])
        self.send(accept(old), 409)
        self.assertFalse(Operation.objects.exists())

    def test_second_reading_cannot_cite_a_conflicting_number_to_approve_an_offer(self):
        self.send(command("quote", fields={k: v for k, v in STAY.items() if k != "rooms"}))
        self.transport.side_effect = [proposal(("rooms", "1", "1 номер")),
                                      proposal(("rooms", "1", "3 подушки"))]
        result = self.send(command("message", text="Нужен 1 номер и 3 подушки"))
        self.assertEqual(self.transport.call_count, 2)
        self.assertNotIn("offer", result)
        self.assertNotIn("rooms", Case.objects.get().fields)
        self.assertFalse(Offer.objects.exists())

    def test_approved_faq_preserves_one_outstanding_date_question(self):
        self.publish_faq()
        self.transport.return_value = proposal(intent="clarify", ask="check_in")
        first = self.ask("С 14 по 16 января")
        self.assertIn("год", first["reply"])
        self.transport.return_value = proposal(intent="clarify")
        self.assertEqual(self.ask()["reply"], ENTRY["answer"])
        self.transport.return_value = proposal(("check_in", "2027-01-14", "2027"),
                                               ("check_out", "2027-01-16", "2027"))
        self.assertEqual(self.ask("2027")["mode"], "auto")
        packet = json.loads(json.loads(self.transport.call_args_list[2].args[0])["input"])
        self.assertEqual(packet["clarification"]["text"], "С 14 по 16 января")
        self.assertNotIn(ENTRY["answer"], str(packet))
        self.assertEqual(Case.objects.get().fields["check_out"], "2027-01-16")

    def test_corrected_offer_replaces_old_one_then_disagreement_withdraws_it(self):
        first = self.issue()
        self.transport.return_value = proposal(("check_out", "2027-01-04", "4 января 2027"))
        second = self.ask("Поменяйте выезд на 4 января 2027")["offer"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(second["calculation"]["check_out"], "2027-01-04")
        self.send(accept(first), 409)
        self.transport.side_effect = [proposal(("check_out", "2027-01-02", "2 января 2027")),
                                      proposal(intent="clarify")]
        result = self.ask("Всё-таки 2 января 2027?")
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(Case.objects.get().fields["check_out"], "2027-01-04")
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(second), 409)
        self.assertFalse(Operation.objects.exists())

    def test_repeating_one_unchanged_fact_cannot_refresh_a_price_after_missed_correction(self):
        first = self.issue()
        self.transport.return_value = proposal(("adults", "2", "2 взрослых"))
        result = self.ask("Сдвиньте проживание на 10–12 февраля, всё так же 2 взрослых")
        self.assertEqual(result["mode"], "waiting")
        self.assertNotIn("offer", result)
        self.assertEqual(Offer.objects.count(), 1)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(first), 409)
        self.assertFalse(Operation.objects.exists())

    def test_verifier_can_detect_a_dropped_date_change_and_withdraw_the_offer(self):
        first = self.issue()
        change = ("adults", "1", "едет один взрослый")
        self.transport.side_effect = [
            proposal(change),
            proposal(change, ("check_in", "2027-02-10", "10 февраля"),
                     ("check_out", "2027-02-12", "12 февраля 2027"))]
        result = self.ask("Переезжаем с 10 февраля по 12 февраля 2027, едет один взрослый")
        self.assertEqual(self.transport.call_count, 2)
        extraction, verification = [json.loads(call.args[0]) for call in self.transport.call_args_list]
        self.assertNotEqual(extraction["instructions"], verification["instructions"])
        from .core.price_dialogue import DRAFT
        from .core import chat_privacy
        self.assertEqual(verification["instructions"], model_transport._COMPLETE + model_transport._DRAFT + DRAFT
                         + model_transport._SCOPE_GUARD
                         + model_transport._QUANTITY + model_transport._LISTS + model_transport._WITHDRAW
                         + chat_privacy.DRAFT)
        packet = json.loads(verification["input"])
        self.assertIs(packet["draft_quote"], True)
        public = {"check_in", "check_out", "rooms", "adults", "category", "children_ages", "guest_count"}
        self.assertEqual({f["id"] for f in packet["fields"]}, public)
        self.assertEqual(packet["facts"], STAY)
        self.assertNotIn("contact", packet["field_guidance"])
        self.assertEqual(result["mode"], "waiting")
        self.assertEqual(Case.objects.get().fields, STAY)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(first), 409)
        self.assertFalse(Operation.objects.exists())
