"""§§3.2.1–6. Exercise actual offer storage and pricing, with synthetic model proposals."""
from datetime import timedelta
import json
import os
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Case, CaseEvent, Offer, Operation
from .test_api import Lab, command, accept, BASE, post
from .test_changes34 import LESSON
from .test_guard35 import read
from .test_model_transport import change


def option(key="original", *changes):
    return read("compare_ru", key, list(changes))


def magnitude(value, evidence):
    return read("number", "", [change("magnitude", value, evidence)])


def description(changes):
    claims = {key: dict(value="", evidence="") for key in ("adults", "children_ages", "rooms", "duration")}
    for item in changes:
        claims[item["field"]] = dict(value=item["value"], evidence=item["evidence"])
    return read("description", "", claims)


def length(text, count=3):
    return change("check_out", "@N" + str(count), text)


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Comparisons(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_API_KEY="fake", AXON_OPENAI_MODEL="offline"))
        self.api = self.enterContext(patch.object(openai_provider, "_post"))
        fixture = Path(__file__).resolve().parents[1] / "outputs/pilot/profile51-family.json"
        self.config = json.loads(fixture.read_bytes())
        self.configure(self.config)
        self.open()
        self.family = dict(check_in="2026-12-21", check_out="2026-12-23", adults=2,
                           rooms=1, children_ages="6", category="Twin")
        self.offer = self.issue(self.family)

    def before(self):
        return (list(Case.objects.order_by("pk").values("fields", "stage", "revision")),
                *[list(t.objects.order_by("pk").values()) for t in (Offer, Operation, CaseEvent)])

    def ask(self, text, vote, review=None, position=None):
        before = self.before()
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = ([vote, review or vote] + ([position] if position else [])
                                if not callable(review) else review)
        event = command("message", text=text)
        result = self.send(event)
        self.last_result = result
        self.assertEqual(result["mode"], "auto", result)
        self.assertEqual(self.before(), before)
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.api.call_count, 3 if position else 2)
        return result["reply"]

    def local_second(self, text, quote):
        proof = read("position", "", [change("position", "2", quote)])
        return self.ask(text, option(""), option("here:2"), proof)

    def pair(self):
        return self.ask("А без сына на три ночи, пока сравниваю?",
                        option("original", change("children_ages", "none", "без сына"), length("три ночи")))

    def test_both_group_and_length_change_compare_verified_totals(self):
        reply = self.pair()
        for fragment in ("15 000 KGS", "на 1 600 KGS дороже", "13 400 KGS", "ребёнок 6 лет", "23.12.2026"):
            self.assertIn(fragment, reply)
        repeat = self.ask("How much more than the original?", read("compare_en", "v1"))
        self.assertIn("1 600 KGS more", repeat)
        self.assertIn("13 400 KGS", repeat)
        self.assertIn("15 000 KGS", repeat)

    def test_matching_wrong_position_cannot_authorize_price_or_review(self):
        self.pair()
        for text in ("Покажите второй вариант", "Экинчи вариант канча?", "Show the second option"):
            with self.subTest(text=text):
                self.assertNotIn("KGS", self.ask(text, option("original")))
                self.assertFalse(self.last_result.get("choice_id"))
        self.assertIn("15 000 KGS", self.ask("Покажите второй вариант", option("v1")))
        self.assertTrue(self.last_result.get("choice_id"))

    def test_recent_price_difference_first_and_both_totals_retained(self):
        original = self.pair()
        reply = self.ask("А насколько дороже выходит?", option("v1"))
        self.assertLess(len(reply), len(original))
        self.assertTrue(reply.startswith("Демо · На 1 600 KGS дороже."))
        self.assertIn("5 000 KGS", reply)
        for fragment in ("15 000 KGS", "13 400 KGS", "ребёнок 6 лет", "23.12.2026", "24.12.2026"):
            self.assertIn(fragment, reply)
        self.now.return_value += timedelta(hours=1)
        expired = self.ask("Второй сколько стоит сейчас?", option("v1"))
        self.assertNotIn("1 600", expired)
        self.assertNotIn("13 400", expired)

    def test_same_inherited_duration_is_recall_in_either_order(self):
        self.pair()
        first = option()
        repeated = option("original", length("на тот же срок", 2))
        for a, b in ((first, repeated), (repeated, first)):
            reply = self.ask("Всё же с ребёнком, на тот же срок, что в начале. Сколько?", a, b)
            self.assertIn("13 400 KGS", reply)
            self.assertNotIn("15 000", reply)

    def test_disputed_increment_asks_about_known_duration_without_price(self):
        self.pair()
        reply = self.ask("What about the option for the extra night?", read("compare_en", "v1"),
                         read("compare_en", "v1", [change("check_out", "+1", "the extra night")]))
        self.assertIn("How many nights", reply)
        self.assertNotIn("3 nights", reply)
        self.assertNotIn("KGS", reply)
        again = self.ask("Yes", read("compare_en", "answer:v1"))
        self.assertNotIn("KGS", again)
        self.assertIn("How many nights", again)
        self.assertIn("15 000", self.ask("Three nights",
                                         read("compare_en", "answer:v1", [length("Three nights")])))

    def test_group_discount_is_relative_to_live_original_only(self):
        result = self.ask("А без сына на тот же срок?",
                          option("original", change("children_ages", "none", "без сына")))
        self.assertIn("10 000 KGS", result)
        self.assertIn("на 3 400 KGS дешевле", result)
        self.assertIn("13 400 KGS", result)
        self.now.return_value += timedelta(hours=1)
        refreshed = self.ask("Сколько сейчас второй вариант?", option("v1"))
        self.assertNotIn("13 400", refreshed)
        self.assertNotIn("дешевле", refreshed)

    def test_comparison_against_original_requires_separate_baseline_role(self):
        from django.db import transaction
        text = "Сравните две и три ночи, пожалуйста. Всё остальное то же."
        vote = option("original", length("три ночи"))
        new = change("duration", 3, "три ночи")
        old = change("previous", 2, "две")
        for last in (read("other"), read("preview", "", [new]),
                     read("preview", "", [new, change("previous", 2, "три")]),
                     read("preview", "", [old, change("duration", 4, "три ночи")])):
            # Each unsuccessful clarification establishes its own pending choice.
            with transaction.atomic():
                reply = self.ask(text, vote, position=last)
                self.assertNotIn("KGS", reply)
                self.assertNotIn("Хотите сравнить", reply)
                transaction.set_rollback(True)
        result = self.ask(text, vote, position=read("preview", "", [old, new]))
        self.assertIn("20 100", result)
        self.assertIn("13 400", result)
        self.assertIn("6 700", result)
        data = json.loads(json.loads(self.api.call_args.args[0])["input"])
        self.assertEqual(data["current_duration"], 2)
        self.assertNotIn("changes", data)
        self.assertNotIn("comparison", data)

    def test_unrelated_number_is_not_a_baseline(self):
        result = self.ask("А если четыре человека на три ночи?", option("original", length("три ночи")))
        self.assertNotIn("KGS", result)
        result = self.ask("Вместо двух ночей подольше?", option("original", length("подольше")))
        self.assertNotIn("KGS", result)

    def brothers(self):
        return self.ask("Вместо сына брат, трое взрослых, без детей. Что за три ночи?",
                        option("original", change("adults", "3", "трое взрослых"),
                               change("children_ages", "none", "без детей"), length("три ночи")))

    def test_preference_survives_review_objection_and_new_prices(self):
        self.assertIn("15 000", self.pair())
        self.assertIn("отложим", self.ask("Вдвоём точно не поедем", read("decline_ru", "v1")))
        self.assertIn("ребёнок", self.ask("Мне ближе семейный", read("prefer_ru", "original")))
        view = self.choice_context([])
        self.assertIsNone(view["recent"])
        self.assertEqual(view["declined"], ["v1"])
        self.assertIn("бюджет", self.ask("Дороговато", read("price_budget_ru")))
        self.assertIn("15 000", self.ask("Хотя напомни второй", option("revisit:v1")))
        self.assertEqual(self.choice_context([])["preferred"], "original")
        self.now.return_value += timedelta(minutes=40)
        self.republish("hotel", "family-test", nightly="7200.00")
        self.assertIn("14 400", self.ask("А мой выбор сейчас?", option()))
        view = self.choice_context([])
        self.assertEqual((view["preferred"], view["recent"]), ("original", "v1"))
        self.assertNotIn("declined", view)
        self.assertIn("скидку", self.ask("А уступите?", read("price_discount_ru")))
        self.assertIn("budget", self.ask("Out of my range", read("price_budget_en")))
        self.assertIn("Прежнюю", self.ask("Ладно, беру", read("price_consider_ru")))
        self.assertIn("14 400", self.ask("А выбранный сейчас?", option()))
        self.send(accept(self.offer), 409)
        self.assertFalse(Operation.objects.exists())

    def test_only_a_verified_draft_review_can_resolve_mixed_intents(self):
        self.pair()
        text = "Мне второй вариант покажите в заявке, пока ничего не отправляйте"
        compare, prefer = option("v1"), read("prefer_ru", "v1")
        position = read("position", "", [change("position", "2", "второй")])
        for vote in (read("other"), read("position", "", [change("position", "1", "второй")]),
                     read("position", "", [change("position", "2", "вариант")])):
            self.assertNotIn("KGS", self.ask(text, compare, prefer, vote))
            self.assertFalse(self.last_result.get("choice_id"))
        for first, second in ((compare, prefer), (prefer, compare)):
            self.assertIn("15 000 KGS", self.ask(text, first, second, position))
            self.assertTrue(self.last_result["choice_id"])
            data = json.loads(json.loads(self.api.call_args.args[0])["input"])
            self.assertEqual(data, {"text": text, "positions": ["1", "2"]})
            self.assertNotIn("preferred", Offer.objects.get().case.focus["comparisons"])
        self.assertNotIn("KGS", self.ask(text, compare, prefer, read("privacy_ru")))
        self.assertFalse(self.last_result.get("choice_id"))

    def test_disputed_choice_never_changes_focus_or_grants_a_price(self):
        self.pair()
        vote = read("prefer_ru", "original")
        for review in (option(), read("prefer_ru", "v1"), read("decline_ru", "original")):
            self.assertNotIn("KGS", self.ask("Тот, с которого начали", vote, review))
            self.assertNotIn("preferred", self.choice_context([]))
        self.ask("Без ребёнка не поедем", read("decline_ru", "v1"))
        self.assertNotIn("KGS", self.ask("А этот?", option("v1")))
        self.assertIsNone(self.choice_context([])["recent"])
        self.assertIn("15 000", self.ask("Снова про второй", option("revisit:v1")))

    def test_forgotten_choice_leaves_no_dangling_preference_or_decline(self):
        self.pair()
        self.ask("Мне больше нравится вдвоём", read("prefer_ru", "v1"))
        for n in (4, 5, 6):
            self.ask(f"А с ребёнком на {n} ночей?", option("original", length(f"{n} ночей", n)))
        self.ask("Первоначальный", option())
        view = self.choice_context([])
        self.assertNotIn("preferred", view)
        self.assertNotIn("v1", view["options"])
        self.assertTrue(view["truncated"])

    def test_private_second_reading_blocks_price_and_preference_until_local_return(self):
        self.pair()
        for vote in (read("price_discount_ru"), option(), read("prefer_ru", "v1")):
            denial = self.ask("У жены в другом чате дешевле?", vote, read("privacy_ru"))
            self.assertIn("другого чата", denial)
            self.assertEqual(denial, self.ask("А у неё?", option(""), read("other")))
            self.assertIn("15 000", self.local_second("Вернёмся к нашему второму здесь", "второму"))

    def test_sold_out_group_can_be_rechecked_after_reopening(self):
        self.republish("sport", "yoga-class", stock=3)
        self.open("sport")
        self.issue(dict(LESSON, participants=3))
        four = change("participants", "4", "на четверых")
        self.assertIn("4 чел.", self.ask("А на четверых?", option("original", four), position=magnitude(4, "четверых")))
        self.now.return_value += timedelta(minutes=40)
        self.assertIn("4 чел.", self.ask("А сейчас на четверых?", option("v1", four), position=magnitude(4, "четверых")))
        self.republish("sport", "yoga-class", stock=4, unit="550.00")
        self.assertIn("2 200", self.ask("А сейчас на четверых?", option("v1", four), position=magnitude(4, "четверых")))
        self.republish("sport", "yoga-class", stock=3)
        self.assertNotIn("KGS", self.ask("А теперь?", option("v1"), position=read("unchanged")))
        self.assertIn("1 650", self.ask("А втроём?", option("original", change("participants","3","втроём")), position=magnitude(3, "втроём")))

    def test_pending_term_cannot_be_overwritten_by_historical_preference(self):
        self.pair()
        self.ask("А на четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        reply = self.ask("Больше нравится второй", read("prefer_ru", "answer:v1"))
        self.assertNotIn("ночей — 3", reply)
        self.assertIn("20 000", self.ask("Да, второй", option("answer:v1")))
        self.assertEqual(self.choice_context(["original", "v1"])["pending"], 4)

    def test_decline_filters_pending_question_and_named_requires_duration(self):
        self.pair()
        self.ask("Отложим второй", read("decline_ru", "v1"))
        self.now.return_value += timedelta(minutes=40)
        self.assertNotIn("KGS", self.ask("А этот?", option("named:v1")))
        question = self.ask("А на четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        self.assertNotIn("без детей", question)
        self.assertIn("26 800", self.ask("Да", option("answer:original")))
        self.choice_context(["original"])

    def test_private_lookup_in_second_edit_reading_preserves_current_offer(self):
        self.open("sport")
        self.issue(LESSON)
        vote = read("update", "", [change("participants", "4", "4 человека")])
        self.assertIn("другого чата", self.ask("По записи из другого чата поменяйте на 4 человека",
                                              vote, read("privacy_ru")))

    def test_rejected_group_cannot_be_silently_restored_by_an_override(self):
        self.open("sport")
        self.issue(dict(LESSON, participants=3))
        four = option("original", change("participants", "4", "на четверых"))
        self.ask("А на четверых?", four, position=magnitude(4, "четверых"))
        self.assertNotIn("ориентируемся", self.ask("Нам лучше на 5 человек", read("prefer_ru", "v1")))
        self.ask("Четверых исключаем", read("decline_ru", "v1"))
        question = self.ask("А на четверых?", four, position=magnitude(4, "четверых"))
        self.assertNotIn("KGS", question)
        self.assertNotIn("4", question)
        self.assertIn("1 500", self.ask("Да", option("answer:original")))
        self.choice_context(["original"])

    def test_disagreement_on_extension_and_set_aside_reference_is_not_a_transfer(self):
        self.pair()
        self.ask("Вдвоём отпадает", read("decline_ru", "v1"))
        self.ask("Мне нравится с сыном", read("prefer_ru", "original"))
        self.ask("Ещё одну ночь?", option("original", change("check_out", "+1", "Ещё одну ночь")))
        self.now.return_value += timedelta(minutes=40)
        question = self.ask("The one I liked without that extra night?", read("compare_en", "original"),
                            read("compare_en", "named:original", [change("check_out", "-1", "without that extra night")]))
        self.assertIn("2 nights", question)
        self.assertNotIn("KGS", question)
        self.assertIn("13 400", self.ask("Yes", read("compare_en", "answer:original")))
        self.assertNotIn("KGS", self.ask("Вернёмся к тому, что отложили", option(), option("ambiguous")))
        self.now.return_value += timedelta(minutes=6)
        self.assertIn("15 000", self.ask("К отложенному", option("revisit:v1")))

    def test_preferred_pronoun_needs_exact_isolated_evidence(self):
        self.pair()
        self.ask("Мне больше нравится семейный", read("prefer_ru", "original"))
        self.now.return_value += timedelta(minutes=40)
        self.republish("hotel", "family-test", nightly="7200.00")
        text = "Sorry, back now. How much is the one I liked, without that extra night?"
        check = read("reference", "", [change("reference", "en", "the one I liked")])
        reply = self.ask(text, option(), read("compare_en", "original"), check)
        self.assertIn("Current total — 14 400", reply)
        data = json.loads(json.loads(self.api.call_args_list[2].args[0])["input"])
        self.assertEqual(data, {"text":text})
        for bad in (read("other"), read("reference", "", [change("reference", "en", "one")]),
                    read("reference", "", [change("reference", "en", "the one I liked")])):
            self.assertNotIn("KGS", self.ask("Price for one night?", option(), option(), bad))
            self.now.return_value += timedelta(minutes=6)
        self.assertNotIn("KGS", self.ask("The one I liked for 5 nights", option()))

    def prepare_action(self):
        return command("quote", case_id=self.last_result["case_id"], choice_id=self.last_result["choice_id"])

    def test_choice_is_not_consent_and_old_tab_cannot_submit_a_family(self):
        self.offer = self.issue(dict(self.family, guest_count=3))
        self.pair()
        earlier = self.prepare_action()
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], self.offer["id"])
        self.ask("Второй больше нравится, но пока не оформляйте", read("prefer_ru", "v1"))
        pick = self.prepare_action()
        self.assertNotIn(earlier["choice_id"], str(self.api.call_args_list))
        before = self.before()
        self.send(earlier, 409)
        self.send(command("quote", fields={"contact":"lab@example.invalid"}), 409)
        self.send(command("quote", fields={"adults":2}), 409)
        self.send(command("quote", rate_id="family-test"), 409)
        self.send(accept(self.offer), 409)
        self.send(command("quote"), 409)
        self.assertEqual(before, self.before())
        state = self.guest.get(self.path).json()
        self.assertTrue(state["review_required"])
        self.assertIsNone(state["offer"])
        self.assertNotIn("contact", state["fields"])
        fresh = self.send(pick)["offer"]
        self.assertTrue(self.send(pick)["duplicate"])
        self.send(self.prepare_action(), 409)
        self.send(accept(self.offer), 409)
        self.assertNotEqual(fresh["id"], self.offer["id"])
        self.assertEqual(fresh["total"], "15000.00")
        self.assertEqual(self.guest.get(self.path).json()["fields"],
                         dict(self.family, guest_count=2, children_ages="none", check_out="2026-12-24"))
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        event = accept(fresh)
        self.assertEqual(self.send(event)["stage"], "requested")
        self.assertTrue(self.send(event)["duplicate"])
        self.send(accept(fresh), 409)
        self.assertEqual(str(Operation.objects.get().offer_id), fresh["id"])
        self.assertEqual(CaseEvent.objects.get(kind="consent").payload["offer_id"], fresh["id"])

    def test_choice_cannot_cross_chat_or_import_client_overrides(self):
        self.pair()
        pick = self.prepare_action()
        self.send(dict(pick, fields={"adults":1}), 400)
        self.send(dict(pick, rate_id="rate-a"), 400)
        self.send(command("quote", choice_id=pick["choice_id"]), 400)
        self.open()
        self.issue(self.family)
        self.pair()
        self.send(dict(self.prepare_action(), choice_id=pick["choice_id"]), 409)
        self.assertEqual(self.guest.get(self.path).json()["fields"], self.family)

    def test_review_is_retired_after_another_turn_expiry_or_catalog_change(self):
        self.pair()
        first = self.prepare_action()
        self.ask("По поводу заказа из другого чата", read("privacy_ru"))
        self.send(first, 409)
        self.local_second("Вернёмся к здешнему второму", "второму")
        pending = self.prepare_action()
        self.now.return_value += timedelta(minutes=6)
        self.send(pending, 409)
        self.ask("Второй сейчас?", option("v1"))
        self.republish("hotel", "rate-a", nightly="5600.00")
        self.send(self.prepare_action(), 409)
        self.assertEqual(self.guest.get(self.path).json()["fields"], self.family)
        self.ask("Второй сейчас?", option("v1"))
        self.assertEqual(self.send(self.prepare_action())["offer"]["total"], "16800.00")

    def test_declined_original_cannot_be_revived_by_another_comparison(self):
        self.pair()
        self.ask("Первый отпадает", read("decline_ru", "original"))
        case = Case.objects.get(pk=self.last_result["case_id"])
        case.focus.pop("review_offer")  # In-flight 0.58 conversation
        case.save(update_fields=["focus"])
        self.send(accept(self.offer), 409)
        self.ask("А всё же первый?", option("revisit:original"))
        self.send(accept(self.offer), 409)
        fresh = self.send(self.prepare_action())["offer"]
        self.assertNotEqual(fresh["id"], self.offer["id"])
        self.assertEqual(fresh["total"], self.offer["total"])

    def test_membership_and_class_review_bind_the_displayed_activity(self):
        for facts, total in ((dict(LESSON, participants=3), "2000.00"),
                             (dict(service="yoga", kind="membership", participants=3), "12000.00")):
            self.open("sport")
            old = self.issue(facts)
            self.ask("А на четверых?", option("original", change("participants","4","на четверых")), position=magnitude(4, "четверых"))
            self.ask("Второй предпочтительнее", read("prefer_ru", "v1"))
            self.send(accept(old), 409)
            fresh = self.send(self.prepare_action())["offer"]
            self.assertEqual(fresh["total"], total)
            self.assertEqual(self.guest.get(self.path).json()["fields"], dict(facts, participants=4))
            self.assertEqual(self.send(accept(fresh))["stage"], "requested")

    def test_unavailable_preference_never_falls_back_to_original(self):
        self.open("sport")
        old = self.issue(dict(LESSON, participants=3))
        self.ask("А на четверых?", option("original", change("participants","4","на четверых")), position=magnitude(4, "четверых"))
        self.republish("sport", "yoga-class", stock=3)
        self.ask("Нравится второй вариант", read("prefer_ru", "v1"))
        before = self.before()
        self.send(self.prepare_action(), 409)
        self.send(accept(old), 409)
        self.assertEqual(self.before(), before)

    def test_preference_cannot_rebind_same_key_to_another_category(self):
        self.open()
        self.issue({k:v for k,v in self.family.items() if k != "category"})
        self.pair()
        self.republish("hotel", "rate-a", category="Double")
        self.ask("Нравится второй", read("prefer_ru", "v1"))
        before = self.before()
        self.send(self.prepare_action(), 409)
        self.assertEqual(self.before(), before)

    def show_class(self):
        self.open("sport")
        reply = self.send(command("quote", fields=dict(service="yoga", kind="class", participants=3)))
        self.assertIn("подходит это занятие", reply["reply"])
        self.assertNotIn("offer", reply)

    def test_semantic_selection_of_the_only_shown_session_is_not_consent(self):
        self.show_class()
        self.api.side_effect = [read("choose_displayed")] * 2
        reply = self.send(command("message", text="Да, это занятие подходит."))
        self.assertEqual(reply["mode"], "auto", reply)
        self.assertEqual(reply["offer"]["total"], "1500.00")
        self.assertEqual(reply["offer"]["calculation"]["session"], "slot-1")
        self.assertEqual(self.api.call_count, 2)
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        self.assertFalse(Operation.objects.exists())

    def test_single_session_needs_two_votes_and_the_same_publication(self):
        self.show_class()
        self.api.side_effect = [read("choose_displayed"), read("clarify")]
        self.assertNotIn("offer", self.send(command("message", text="А это подходит?")))
        self.republish("sport", "yoga-class", unit="550.00")
        self.api.side_effect = [read("choose_displayed")] * 2
        result = self.send(command("message", text="Да, подходит"))
        self.assertNotIn("offer", result)
        self.assertIn("1 650", result["reply"])
        self.assertNotIn("session_id", self.guest.get(self.path).json()["fields"])

    def test_incompatible_publication_resolves_pending_turn_without_a_selection(self):
        from .core.common import Conflict
        self.show_class()
        self.api.side_effect = [read("choose_displayed")] * 2
        with patch("axon.studio.live_config", side_effect=Conflict("profile_changed")):
            result = self.send(command("message", text="Да, это занятие подходит"))
        self.assertFalse(result["interpreting"])
        self.assertEqual(result["mode"], "waiting")
        self.assertNotIn("offer", result)
        self.assertNotIn("session_id", self.guest.get(self.path).json()["fields"])
        self.assertFalse(Operation.objects.exists())

    def test_displayed_session_can_change_to_membership_without_stale_rate(self):
        self.show_class()
        self.api.side_effect = [read("choose_displayed")] * 2
        quote = self.send(command("message", text="Да, подходит"))["offer"]
        self.api.side_effect = [read("update", "", [change("kind","membership","абонемент")])] * 2
        reply = self.send(command("message", text="Передумали, нам нужен абонемент"))
        self.assertEqual(reply["offer"]["total"], "9000.00")
        self.assertNotIn("session_id", self.guest.get(self.path).json()["fields"])
        self.send(accept(quote), 409)

    def test_displayed_session_and_prepared_option_still_support_rechecks(self):
        self.show_class()
        self.api.side_effect = [read("choose_displayed")] * 2
        self.send(command("message", text="Да, подходит"))
        four = change("participants","4","на четверых")
        self.ask("А на четверых?", option("original", four), position=magnitude(4, "четверых"))
        self.ask("Мне нравится второй", read("prefer_ru", "v1"))
        self.now.return_value += timedelta(minutes=40)
        self.republish("sport","yoga-class", stock=4, unit="550.00")
        self.assertIn("2 200", self.ask("Теперь на четверых?", option("v1", four), position=magnitude(4, "четверых")))
        fresh = self.send(self.prepare_action())["offer"]
        self.assertEqual(fresh["total"], "2200.00")
        self.now.return_value += timedelta(minutes=40)
        self.assertIn("2 200", self.ask("А сейчас на четверых?", option("original", four), position=magnitude(4, "четверых")))
        self.send(accept(fresh), 409)

    def test_expired_session_question_cannot_be_accepted_silently(self):
        self.show_class()
        self.now.return_value += timedelta(minutes=6)
        self.api.side_effect = [read("choose_displayed")] * 2
        result = self.send(command("message", text="Да"))
        self.assertNotIn("offer", result)
        self.assertNotIn("session_id", self.guest.get(self.path).json()["fields"])

    def test_contact_screen_is_not_a_request_to_send_anything(self):
        for text in ("Телефон оставлять не хочу.", "Мой номер +996 000 000 000"):
            result = self.send(command("message", text=text))
            self.assertIn("контакт не нужен", result["reply"])
            self.assertNotIn("другого чата", result["reply"])
            self.assertNotIn("000", result["reply"])
            self.assertEqual(result["mode"], "auto")
        self.api.assert_not_called()
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())

    def test_repeated_group_requires_blind_evidence_and_matching_count(self):
        text = "Мы с подругой на йогу один раз, сколько за двоих?"
        def vote(quote, count="2"):
            return read("update", "", [change("service", "yoga", "йогу"),
                                       change("kind", "class", "один раз"), change("participants", count, quote)])
        left, right = vote("Мы с подругой"), vote("двоих")
        for votes, ok in (([left,right,right], True), ([right,left,right], True),
                          ([left,right,read("clarify")], False), ([left,right,vote("двоих","3")], False),
                          ([left,vote("двоих","3")], False)):
            self.open("sport")
            self.api.reset_mock(side_effect=True)
            self.api.side_effect = votes
            result = self.send(command("message", text=text))
            self.assertEqual(self.api.call_count, len(votes), result)
            fields = self.guest.get(self.path).json()["fields"]
            self.assertEqual(fields, dict(service="yoga", kind="class", participants=2) if ok else {})
            if len(votes) == 3:
                payload = json.loads(self.api.call_args.args[0])
                self.assertNotIn("alternate_span", payload["input"])
                self.assertNotIn("changes", json.loads(payload["input"]))
            self.assertFalse(Operation.objects.exists())

    def test_independent_citations_for_same_public_choice_require_full_recheck(self):
        text = "Разок на йогу, нас трое. Сколько выйдет без абонемента?"
        def vote(kind, phrase):
            return read("update", "", [change("service", "yoga", "йогу"),
                                       change("kind", kind, phrase), change("participants", "3", "нас трое")])
        a, b = vote("class", "Разок"), vote("class", "без абонемента")
        different = vote("membership", "абонемента")
        for votes, ok in (([a,b,b], True), ([a,b,different], False), ([a,different], False)):
            self.open("sport")
            self.api.reset_mock(side_effect=True)
            self.api.side_effect = votes
            result = self.send(command("message", text=text))
            self.assertEqual(self.api.call_count, len(votes))
            self.assertEqual(result["mode"], "auto" if ok else "waiting", result)
            fields = self.guest.get(self.path).json()["fields"]
            self.assertEqual(fields, dict(service="yoga", kind="class", participants=3) if ok else {})
            self.assertFalse(Operation.objects.exists())

    def test_two_uncertain_replies_cannot_choose_a_display_or_loop_forever(self):
        self.show_class()
        self.api.side_effect = [read("clarify"), read("clarify")]
        first = self.send(command("message", text="Эм…"))
        self.assertEqual(first["mode"], "auto")
        self.assertIn("подходит это занятие", first["reply"])
        self.assertEqual(self.send(command("message", text="Не знаю"))["mode"], "waiting")
        self.assertFalse(Operation.objects.exists())

    def test_switch_and_return_prices_without_replacing_the_offer(self):
        self.assertIn("15 000", self.pair())
        self.assertIn("5 000", self.ask("А вдвоём на одну ночь?", option("v1", length("одну ночь", 1))))
        self.assertIn("20 100", self.ask("Вернёмся к первому с сыном, на три ночи?",
                                        option("original", length("три ночи"))))
        self.assertIn("13 400", self.ask("А изначально?", option()))
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"], self.offer["id"])
        self.assertEqual(self.send(accept(self.offer))["stage"], "requested")

    def test_unpriced_variant_and_same_count_require_one_clarification(self):
        self.assertNotIn("KGS", self.brothers())
        text = "Нас всё так же трое, за три ночи сколько?"
        question = self.ask(text, option("ambiguous", change("guest_count", "3", "Нас всё так же трое"),
                                         length("три ночи")))
        self.assertNotIn("KGS", question)
        self.assertIn("ребёнок 6 лет", question)
        self.assertIn("3 взрослых", question)
        self.assertIn("20 100", self.ask("С сыном", option("answer:original")))
        self.assertNotIn("KGS", self.ask("А с братом?", option("v1")))

    def test_legacy_duration_cannot_hide_a_conflicting_configuration(self):
        self.brothers()
        prompt = self.ask("На три ночи сколько?", read("compare_duration", "", [length("три ночи")]),
                          read("preview", "", [change("duration", 3, "три ночи")]))
        self.assertIn("?", prompt)
        self.assertNotIn("KGS", prompt)
        self.assertIn("20 100", self.ask("Первый вариант", option("answer:original")))

    def test_sport_recall_and_capacity(self):
        self.open("sport")
        self.offer = self.issue(dict(LESSON, participants=3))
        self.assertIn("2 000", self.ask("А на 4 человека?", option("original", change("participants", "4", "4 человека"))))
        unavailable = self.ask("Если ещё один с нами?", option("v1", change("participants", "+1", "ещё один")))
        self.assertNotIn("KGS", unavailable)
        self.assertIn("5 чел.", unavailable)
        self.assertIn("не могу подтвердить места", unavailable)
        self.assertIn("1 500", self.ask("А вначале?", option(), position=read("unchanged")))
        self.assertIn("2 000", self.ask("Вернись ко второму для сравнения", option("v1"), position=read("unchanged")))

    def test_original_and_each_distinct_duration_are_recoverable(self):
        price = self.ask("А на три ночи?", read("compare_duration", "", [length("три ночи")]),
                         read("preview", "", [change("duration", 3, "три ночи")]))
        self.assertIn("20 100", price)
        self.assertIn("15 000", self.ask("А без сына на тот же срок?",
                      option("v1", change("children_ages", "none", "без сына"))))
        self.assertIn("5 000", self.ask("А вдвоём на одну ночь?", option("v2", length("одну ночь", 1))))
        self.assertIn("15 000", self.ask("Вернёмся к длинному вдвоём", option("v2")))
        self.assertIn("13 400", self.ask("А изначально?", option()))

    def test_confirmed_total_filters_only_the_question_not_the_stored_variants(self):
        pair = self.pair()
        self.assertIn("Итого 15 000", pair)
        self.assertIn("5 000", pair)
        self.brothers()
        prompt = self.ask("Same three of us, а на 3 ночи во сколько встанет?",
                          read("compare_duration", "", [length("3 ночи")]),
                          read("preview", "", [change("duration", 3, "3 ночи"),
                               change("same:guest_count", 3, "Same three of us")]))
        self.assertIn("3 взрослых", prompt)
        self.assertIn("ребёнок 6 лет", prompt)
        self.assertNotIn("2 взрослых без детей", prompt)
        self.assertNotIn("KGS", self.ask("Трое", option("answer:v1")))
        self.assertIn("20 100", self.ask("С сыном", option("answer:original")))
        self.assertIn("15 000", self.ask("А вдвоём?", option("v1")))

    def test_relative_values_have_a_known_base_and_explicit_direction(self):
        self.pair()
        self.assertIn("20 000", self.ask("А вдвоём ещё на 1 ночь?",
                      option("v1", change("check_out", "+1", "ещё на 1 ночь"))))
        self.assertIn("10 000", self.ask("А в прошлом варианте на ночь меньше?",
                      option("v1", change("check_out", "-1", "на ночь меньше"))))
        self.assertNotIn("KGS", self.ask("На 1 ночь дольше?",
                         option("v1", change("check_out", "+1", "1 ночь дольше")),
                         option("v1", length("1 ночь", 1))))

    def test_conflicting_reference_does_not_redirect_and_pending_is_not_an_edit(self):
        self.pair()
        self.assertNotIn("KGS", self.ask("А в исходном для двоих на три ночи?",
                         option("original", change("guest_count", "2", "для двоих"), length("три ночи"))))
        self.assertIn("13 400", self.ask("Нет, просто напомни изначальный", option()))

    def test_explicit_recalculation_discards_references(self):
        self.pair()
        new = self.issue(dict(self.family, check_out="2026-12-22"))
        self.assertNotEqual(new["id"], self.offer["id"])
        self.assertNotIn("KGS", self.ask("Ещё раз второй вариант?", option("v1")))
        self.assertNotIn("v1", json.loads(self.api.call_args.args[0])["input"])

    def test_total_alone_cannot_replace_the_same_size_with_a_new_composition(self):
        self.brothers()
        text = "Нас трое, на три ночи"
        self.assertNotIn("KGS", self.ask(text, option("original", change("guest_count", "3", "Нас трое"),
                                                        length("три ночи"))))
        self.assertIn("20 100", self.ask("Трое с ребёнком", option("answer:original",
                      change("guest_count", "3", "Трое с ребёнком"))))

    def test_disputed_edit_and_explicit_staff_request(self):
        self.pair()
        vote = change("check_out", "@N3", "три ночи")
        self.assertNotIn("KGS", self.ask("А три ночи?", read("update", "", [vote]), option("v1", vote)))
        self.api.reset_mock(side_effect=True)
        self.api.return_value = read("handoff")
        self.assertEqual(self.send(command("message", text="Лучше свяжите меня с менеджером"))["mode"], "waiting")

    def test_memory_is_bounded_and_evicted_keys_do_not_change_meaning(self):
        self.pair()
        for n in (4, 5, 6):
            term = f"{n} ночей"
            self.assertIn("KGS", self.ask(term, option("original", length(term, n))))
        self.assertNotIn("KGS", self.ask("Самый первый из дополнительных", option("v1")))
        data = json.loads(self.api.call_args.args[0])["input"]
        self.assertEqual(set(json.loads(data)["comparison"]["options"]), {"original","v2","v3","v4"})

    def test_changed_child_age_does_not_reuse_the_family_price(self):
        self.assertNotIn("KGS", self.ask("Сыну уже 11 лет, сколько на три ночи?",
            option("original", change("children_ages", "11", "Сыну уже 11 лет"), length("три ночи"))))
        self.assertIn("13 400", self.ask("Первая цена?", option()))

    def test_blind_context_has_no_identifiers_contacts_or_prices(self):
        self.pair()
        self.ask("А в том варианте?", option("v1"))
        first, second = [json.loads(c.args[0]) for c in self.api.call_args_list]
        data = json.loads(second["input"])
        self.assertEqual(set(data), {"fields", "text", "comparison"})
        self.assertEqual(data["comparison"], json.loads(first["input"])["comparison"])
        self.assertEqual(data["comparison"]["options"]["v1"]["children_ages"], "none")
        self.assertNotIn("update", second["text"]["format"]["schema"]["properties"]["intent"]["enum"])
        for secret in ("13400", "15000", "contact", str(self.offer["id"]), "без сына"):
            self.assertNotIn(secret, second["input"])

    def test_disagreement_and_unknown_references_never_change_memory(self):
        self.pair()
        for text, first, other in (("Для второго?", option("v1"), option()),
                                   ("А тот?", option("v77"), None),
                                   ("Тогда на 3 ночи?", option("v1", length("3 ночи", 4)), None),
                                   ("Добавьте скидку", option("v1", change("price", "1", "скидку")), None)):
            self.assertNotIn("KGS", self.ask(text, first, other))
        self.open()
        self.issue(self.family)
        self.assertNotIn("KGS", self.ask("А второй?", option("v1")))
        self.assertNotIn("v1", json.loads(self.api.call_args.args[0])["input"])

    def test_expiry_during_read_never_reprices(self):
        self.pair()
        self.now.return_value += timedelta(seconds=299)
        def late(*args, **kwargs):
            self.now.return_value += timedelta(seconds=1)
            return option("v1")
        reply = self.ask("А вдвоём?", option("v1"), late)
        self.assertNotIn("KGS", reply)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])

    def test_explicit_position_is_verified_without_repeating_the_question(self):
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        self.republish("hotel", "rate-a", nightly="5600.00")
        self.ask("На четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        vote = read("compare_en", "answer:v1")
        reply = self.ask("Second one, just us.", vote, vote)
        self.assertIn("22 400", reply)
        self.assertIn("25.12.2026", reply)
        self.assertNotIn("?", reply)
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.ask("На четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        self.assertIn("22 400", self.ask("The second one.", vote, vote))

    def test_locale_is_published_copy_only_and_language_can_change_mid_chat(self):
        self.pair()
        locales = json.loads((Path(__file__).resolve().parents[1] / "outputs/pilot/locale-057.json").read_bytes())
        self.republish("hotel", "rate-a", nightly="5600.00", translations=locales["hotel"]["rate-a"])
        answer = self.ask("Back to the other option please", read("compare_en", "v1"))
        self.assertNotRegex(answer, "[А-Яа-я]")
        self.assertIn("Per room per night", answer)
        self.assertIn("16 800", answer)
        answer = self.ask("Экинчи вариант канча?", read("compare_ky", "v1"))
        self.assertIn("бир түнкү баасы", answer)
        self.assertIn("16 800", answer)
        answer = self.ask("А за второй?", option("v1"))
        self.assertIn("За номер за ночь", answer)

    def test_translation_cannot_change_price_or_omit_package_conditions(self):
        from .supply import validate
        catalog = self.config["catalog"]
        for key, copy in (("rate-a", {"label":"Twin","terms":"Free","total":"0"}),
                          ("rate-a", {"label":"Twin","terms":"Cost 10 KGS"}),
                          ("ny-package", {"label":"Twin","terms":"Included"})):
            row = dict(catalog[key],translations={"en":copy})
            with self.assertRaises(ValueError):
                validate(self.config["profile"],self.config["policy"],dict(catalog,**{key:row}))

    def test_return_position_binds_only_a_unique_nontruncated_option(self):
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        self.republish("hotel", "rate-a", nightly="5600.00")
        vote = read("position", "", [change("position", "2", "второй")])
        self.assertIn("16 800", self.ask("Я вернулась. А второй сейчас сколько выйдет?",
                                         option("ambiguous"), option("v1"), vote))
        data = json.loads(json.loads(self.api.call_args_list[-1].args[0])["input"])
        self.assertEqual(set(data), {"text", "positions"})
        self.assertEqual(data["positions"], ["1","2"])
        self.assertNotIn("KGS", self.ask("А второй?", option(), option("v1")))

    def test_no_ordinal_guess_for_conflicting_quantity_or_wrong_position(self):
        self.pair()
        self.ask("На четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        vote = read("compare_en", "answer:v1")
        for text in ("Second one, one more night", "Second one, 5 nights", "Just two people",
                     "First one, just us", "Just one night", "First or second one?", "Second one more night"):
            self.assertNotIn("KGS", self.ask(text, vote))
        self.assertIn("20 000", self.ask("Второй", option("answer:v1")))

    def test_disputed_expired_ordinal_cannot_be_confirmed_by_an_invalid_third_vote(self):
        self.pair()
        for third in (read("other"), read("position", "", [change("position","1","Second")]),
                      read("position", "", [change("position","2","made up")]),
                      read("position", "", [change("position","2","Sec")])):
            self.now.return_value += timedelta(minutes=40)
            self.assertNotIn("KGS", self.ask("Second please", read("compare_en","ambiguous"),
                                              read("compare_en","v1"), third))

    def test_joint_stock_price_and_explicit_staff_request_after_lapse(self):
        self.open("sport")
        self.issue(dict(LESSON, participants=3))
        self.assertIn("2 000", self.ask("На четверых сколько выйдет?",
                          option("original", change("participants","4","На четверых")), position=magnitude(4, "четверых")))
        self.now.return_value += timedelta(minutes=40)
        self.republish("sport", "yoga-class", stock=3, unit="550.00")
        vote = option("v1", change("participants","4","на четверых"))
        reply = self.ask("Она точно с нами, на четверых всё ещё есть места? Сколько сейчас?", vote, position=magnitude(4, "четверых"))
        self.assertIn("4 чел.",reply)
        self.assertNotIn("KGS",reply)
        self.assertIn("1 650",self.ask("А втроём?", option("original", change("participants", "3", "втроём")), position=magnitude(3, "втроём")))
        self.api.side_effect = [read("handoff")]
        result = self.send(command("message",text="Про места на четверых хочу поговорить с менеджером"))
        self.assertEqual(result["mode"], "waiting")
        self.assertFalse(Operation.objects.exists())

    def test_single_quantity_repeated_by_only_one_reader_is_not_an_edit(self):
        self.open("sport")
        self.issue(dict(LESSON,participants=3))
        self.ask("А на 4 человека?",option("original",change("participants","4","4 человека")))
        self.now.return_value += timedelta(minutes=40)
        self.republish("sport","yoga-class",stock=3,unit="550.00")
        for reverse in (True,False):
            for text, source, number, excerpt, expected in (
                ("Она точно с нами, на четверых всё ещё есть места? Сколько сейчас?",
                 "v1", "4", "на четверых", "не могу подтвердить места"),
                ("А если нас трое?", "original", "3", "нас трое", "1 650"),
                ("What about 3 people?", "original", "3", "3 people", "1 650")):
                votes = [option(source),option(source,change("participants",number,excerpt))]
                self.assertIn(expected, self.ask(text, *(votes[::-1] if reverse else votes)))
        for text, field, excerpt in (("А если нас 4 человека?", "4", "4 человека"),
                                     ("На 3 человека и ещё 2?", "3", "3 человека"),
                                     ("На 5 человек?", "3", "5 человек"),
                                     ("На одного меньше?", "-1", "одного меньше")):
            self.assertNotIn("KGS",self.ask(text, option(), option("original",change("participants",field,excerpt))))

    def republish(self, profile, rate, **changes):
        url = BASE + "/profiles/" + profile
        state = self.admin.get(url).json()
        config = state["config"]
        config["catalog"][rate].update(changes)
        rev = state["revision"]
        self.assertEqual(post(self.admin, url, dict(action="save", config=config, revision=rev)).status_code, 200)
        self.assertEqual(post(self.admin, url, dict(action="publish", revision=rev+1)).status_code, 200)

    def test_lapsed_pair_rechecks_new_source_and_requires_fresh_acceptance(self):
        self.assertIn("15 000", self.pair())
        self.now.return_value += timedelta(minutes=40)
        self.republish("hotel", "rate-a", nightly="5600.00")
        reply = self.ask("Я вернулась. А второй сейчас сколько?", option("v1"))
        self.assertIn("16 800", reply)
        self.assertIn("24.12.2026", reply)
        for call in self.api.call_args_list:
            data = json.loads(json.loads(call.args[0])["input"])
            self.assertTrue(data["comparison"]["recheck"])
            for hidden in ("rate-a", "15000", "13400", "5600", self.offer["id"]):
                self.assertNotIn(hidden, str(data))
        self.assertIsNone(self.guest.get(self.path).json()["offer"])
        self.send(accept(self.offer), 409)
        self.assertFalse(Operation.objects.exists())
        fresh = self.issue(dict(self.family, children_ages="none", check_out="2026-12-24"))
        self.assertNotEqual(self.offer["id"], fresh["id"])
        self.assertEqual(fresh["total"], "16800.00")
        event = accept(fresh)
        self.assertEqual(self.send(event)["stage"], "requested")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(Operation.objects.count(), 1)

    def test_republished_without_pause_and_expired_without_republication(self):
        self.assertIn("15 000", self.pair())
        self.republish("hotel", "rate-a", nightly="5800.00")
        self.assertIn("17 400", self.ask("Сейчас как по второму?", option("v1")))
        self.open()
        self.issue(self.family)
        self.now.return_value += timedelta(minutes=40)
        self.assertIn("13 400", self.ask("А сейчас сколько?", option()))
        self.assertNotIn("v1", str(self.choice_context([])))

    def test_expiry_discards_pending_question_but_new_question_can_be_answered(self):
        self.pair()
        self.ask("А на четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        self.now.return_value += timedelta(minutes=40)
        self.assertIn("?", self.ask("За три ночи сколько?", option("ambiguous", length("три ночи"))))
        self.choice_context([])
        self.assertIn("15 000", self.ask("Второй", option("answer:v1")))
        self.choice_context(["original", "v1"])

    def test_lapsed_sport_capacity_and_no_quote_on_failed_source(self):
        self.open("sport")
        old = self.issue(dict(LESSON, participants=3))
        self.assertIn("2 000", self.ask("На 4 человека?", option("original", change("participants", "4", "4 человека"))))
        self.now.return_value += timedelta(minutes=40)
        self.republish("sport", "yoga-class", stock=3, unit="550.00")
        self.assertNotIn("KGS", self.ask("А на четверых сейчас?", option("v1"), position=read("other")))
        self.assertIn("1 650", self.ask("Тогда первый?", option(), position=read("unchanged")))
        with override_settings(AXON_FIXTURES=False):
            self.assertNotIn("KGS", self.ask("За первый сколько сейчас?", option(), position=read("unchanged")))
        self.send(accept(old), 409)
        self.assertFalse(Operation.objects.exists())

    def test_lapsed_no_fabrication_on_disagreement_or_past_date(self):
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        self.assertNotIn("KGS", self.ask("Сколько сейчас?", option(), option("v1")))
        self.now.return_value += timedelta(days=10)
        self.assertNotIn("KGS", self.ask("Вдвоём тогда?", option("v1")))

    def test_restated_duration_and_position_must_both_match(self):
        self.pair()
        text = "Оформлять не надо, я просто сравниваю. А первый расчёт с ребёнком на две ночи напомните, пожалуйста."
        def proof(rank="1", days="2", span="две ночи"):
            return read("restated", "", [change("reference", rank, "первый"), change("duration", days, span)])
        for wrong in (proof(rank="2"), proof(days="3"), proof(span="две"), read("other")):
            self.assertNotIn("KGS", self.ask(text, option(), position=wrong))
        self.assertIn("13 400", self.ask(text, option(), position=proof()))
        self.assertEqual(json.loads(json.loads(self.api.call_args.args[0])["input"]), {"text": text})
        self.ask("Он уже заплатил?", read("privacy_ru"))
        self.assertIn("другого чата", self.ask(text, option(""), option("here:1"), read("privacy_ru")))
        self.assertEqual("Демо · 13 400 KGS.", self.ask("Здесь " + text, option(""), option("here:1"), proof()))

    def test_recall_price_with_no_submission_is_read_only(self):
        self.pair()
        text = "Погодите, дочка всё-таки едет. Сколько было в самом начале? Ничего пока не оформляйте."
        proof = read("initial", "", [change("reference", "initial", "в самом начале"),
                                    change("price", "total", "Сколько было")])
        reply = self.ask(text, option(), read("other"), proof)
        self.assertIn("13 400", reply)
        self.assertNotIn("?", reply)
        self.assertEqual(json.loads(json.loads(self.api.call_args.args[0])["input"]), {"text": text})
        self.assertNotIn("KGS", self.ask("Пока подумаю", option(), read("other"), proof))
        self.assertNotIn("KGS", self.ask("А вторая цена для 5 человек?", option(), read("other")))
        self.assertIn("другого чата", self.ask("А его заказ?", option(), read("other"), read("privacy_ru")))

    def test_continuation_confirms_include_and_agreed_duration(self):
        self.pair()
        self.ask("А как было сначала?", option())
        term = length("три ночи")
        text = "А с ней на три ночи? Хочу все варианты мужу показать."
        proof = read("continuation", "", [change("reference", "include", "А с ней"),
                                         change("duration", "3", "на три ночи")])
        reply = self.ask(text, option("ambiguous", term), option("original", term), proof)
        self.assertIn("20 100", reply)
        self.assertNotIn("?", reply)
        wire = json.loads(self.api.call_args.args[0])
        self.assertEqual(json.loads(wire["input"]), {"text": text})
        self.assertNotIn("original", wire["instructions"])

    def test_described_recall_with_repeated_length_verifies_the_group_separately(self):
        self.pair()
        self.ask("Завтрак входит?", read("price_inclusion_ru"))
        text = "Нет, спасибо, пока не надо. Напомните лучше, сколько за три ночи без дочки?"
        proof = description([change("duration", "3", "три ночи"),
                             change("children_ages", "none", "без дочки")])
        reply = self.ask(text, option("v1"), option("v1"), proof)
        self.assertIn("15 000", reply)
        self.assertNotIn("?", reply)
        sent = json.loads(json.loads(self.api.call_args.args[0])["input"])
        self.assertEqual(set(sent), {"attributes", "numeric_values", "text"})
        self.assertNotIn("v1", str(sent))

    def test_description_cannot_supply_a_new_group_or_omit_the_duration_unit(self):
        for proof in (description([change("duration", "3", "три ночи")]),
                      description([change("duration", "3", "три"), change("children_ages", "none", "без дочки")]),
                      description([change("duration", "3", "три ночи"), change("children_ages", "none", "лишнее")]),
                      read("other"), read("privacy_ru")):
            self.open()
            self.issue(self.family)
            self.pair()
            reply = self.ask("А за три ночи без дочки сколько было?", option("v1"), option("v1"), proof)
            self.assertNotIn("KGS", reply)

    def test_pause_reading_only_yields_to_independent_matching_replies(self):
        self.pair()
        self.ask("Как было сначала?", option())
        term = length("на три ночи")
        self.ask("А с ней на три ночи?", option("original", term), option("ambiguous", term), read("other"))
        vote = option("answer:original", change("guest_count", "3", "втроём"))
        result = self.ask("Мы с мужем и дочка, втроём.", read("pause"), vote, vote)
        self.assertIn("20 100", result)
        self.assertEqual(self.api.call_args_list[1].args[0], self.api.call_args_list[2].args[0])

    def test_pause_recovery_never_picks_between_equal_size_groups(self):
        self.brothers()
        self.ask("Нас трое, на три ночи", option("original", change("guest_count", "3", "Нас трое"),
                                                 length("три ночи")))
        vote = option("answer:original", change("guest_count", "3", "втроём"))
        reply = self.ask("Мы втроём", read("pause"), vote, vote)
        self.assertNotIn("KGS", reply)
        self.assertIn("3 взрослых", reply)
        self.assertIn("ребёнок", reply)

    def test_waiting_or_disputed_response_never_prices_a_pending_option(self):
        for utterance, review, last in (
                ("Я ещё подумаю", read("other"), None),
                ("Мы втроём", option("answer:original", change("guest_count", "3", "втроём")), read("other")),
                ("Мы втроём", option("answer:original", change("guest_count", "3", "втроём")), read("privacy_ru"))):
            self.open()
            self.issue(self.family)
            self.pair()
            self.ask("Как было сначала?", option())
            term = length("на три ночи")
            self.ask("А с ней на три ночи?", option("original", term), option("ambiguous", term), read("other"))
            result = self.ask(utterance, read("pause"), review, last)
            self.assertNotIn("KGS", result)
            if last and "privacy_ru" in str(last):
                self.assertIn("чат", result)

    def test_short_group_reply_after_inconclusive_pronoun_retains_length(self):
        self.pair()
        self.ask("Сколько было сначала?", option())
        term = length("на три ночи")
        question = self.ask("А с ней на три ночи? Хочу все варианты мужу показать.",
                            option("original", term), option("ambiguous", term), read("other"))
        self.assertNotIn("KGS", question)
        vote = option("answer:original", change("guest_count", "3", "втроём"))
        reply = self.ask("Мы с мужем и дочка, втроём.", vote, position=magnitude(3, "втроём"))
        self.assertIn("20 100", reply)
        self.assertEqual(self.choice_context(["original", "v1"], proof=True)["pending"], 3)

    def test_equal_duration_but_different_group_needs_the_whole_reference(self):
        for prefix, confirmed in (("А с ней", True), ("А не с ней", False)):
            self.open()
            self.issue(self.family)
            self.pair()
            self.ask("Как было в самом начале?", option())
            proof = read("continuation", "", [change("reference", "include", "А с ней" if confirmed else "с ней"),
                                             change("duration", "3", "на три ночи")])
            reply = self.ask(prefix + " на три ночи?", option("original", length("на три ночи")),
                             option("v1"), proof)
            self.assertEqual("20 100" in reply, confirmed)
            if not confirmed:
                self.assertNotIn("KGS", reply)
                self.assertNotIn("KGS", self.ask("Да", option("ambiguous")))

    def test_unconfirmed_reference_keeps_duration_but_never_assumes_composition(self):
        self.pair()
        self.ask("А как было сначала?", option())
        term = length("три ночи")
        proof = read("continuation", "", [change("reference", "include", "с ней"),
                                         change("duration", "4", "на три ночи")])
        question = self.ask("А с ней на три ночи?", option("original", term), option("ambiguous", term), proof)
        self.assertIn("?", question)
        self.assertNotIn("KGS", question)
        self.assertIn("20 100", self.ask("С ребёнком", option("answer:original")))

    def test_duration_without_a_reference_does_not_guess_a_group(self):
        self.pair()
        self.ask("А как было сначала?", option())
        term = length("три ночи")
        question = self.ask("А за три ночи?", option("ambiguous", term), option("original", term), read("other"))
        self.assertNotIn("KGS", question)
        self.assertIn("15 000", self.ask("Без ребёнка", option("answer:v1")))

    def test_repeated_choice_is_numbered_without_renewing_its_clock(self):
        self.pair()
        first = self.ask("На четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        self.now.return_value += timedelta(seconds=60)
        question = self.ask("Тот же", option("answer:original"), option("answer:v1"))
        self.assertNotEqual(first, question)
        self.assertIn("2. ", question)
        self.assertIn("20 000", self.ask("2", option("answer:v1")))
        self.assertTrue(self.choice_context(["original", "v1"])["numbered"])

    def test_numbered_reply_rejects_mismatched_position_and_expires(self):
        self.pair()
        self.ask("На четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        self.now.return_value += timedelta(seconds=180)
        self.ask("Тот же", option("answer:original"), option("answer:v1"))
        self.assertNotIn("KGS", self.ask("2", option("answer:original")))
        self.now.return_value += timedelta(seconds=121)
        self.assertNotIn("KGS", self.ask("2", option("answer:v1")))
        self.choice_context([])

    def test_local_duration_only_asks_between_verified_matches(self):
        self.pair()
        self.ask("С ребёнком на три ночи?", option("original", length("три ночи")))
        self.ask("Он оплатил из другого чата?", read("privacy_ru"))
        proof = description([change("duration", "3", "три ночи")])
        reply = self.ask("А у нас здесь на три ночи сколько?", option(""), option("ambiguous"), proof)
        self.assertNotIn("KGS", reply)
        self.assertIn("без детей", reply)
        self.assertIn("ребёнок", reply)
        self.assertEqual("Демо · 15 000 KGS.", self.ask("Без дочки. Сколько тогда за всё?", option("answer:v1"),
                          option("v1", change("children_ages", "none", "Без дочки"))))
        self.assertEqual(self.choice_context(["v1", "v2"])["pending"], 3)

    def test_agreement_on_exclusion_does_not_override_a_different_pending_duration(self):
        self.pair()
        self.ask("На четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        reply = self.ask("Без дочки", option("answer:v1"),
                         option("v1", change("children_ages", "none", "Без дочки")))
        self.assertNotIn("KGS", reply)
        self.assertIn("20 000", self.ask("2", option("answer:v1")))

    def test_local_numbering_only_uses_displayed_matches(self):
        for key in ("v1", "v2"):
            self.open()
            self.issue(self.family)
            self.pair()
            self.ask("С ребёнком на три ночи?", option("original", length("три ночи")))
            self.ask("У него прошла оплата?", read("privacy_ru"))
            proof = description([change("duration", "3", "три ночи")])
            self.ask("А в этом чате на три ночи?", option(""), option("ambiguous"), proof)
            question = self.ask("Ну тот же", option("ambiguous"))
            self.assertIn("2. ", question)
            reply = self.ask("2", option("answer:" + key))
            self.assertEqual(self.choice_context(["v1", "v2"])["pending"], 3)
            self.assertEqual("20 100" in reply, key == "v2")
            self.assertNotIn("15 000", reply)

    def test_intervening_topic_breaks_a_reference_to_the_last_priced_member(self):
        self.pair()
        self.ask("Сколько было в начале?", option())
        self.ask("Пока подумаю", read("price_consider_ru"))
        term = length("три ночи")
        reply = self.ask("А с ней на три ночи?", option("ambiguous", term), option("original", term))
        self.assertNotIn("KGS", reply)
        self.assertNotIn("last_priced", self.choice_context([]))

    def test_local_positions_include_original_after_private_lookup(self):
        self.pair()
        self.assertIn("20 100", self.ask("С сыном на три ночи?", option("original", length("три ночи"))))
        denial = self.ask("Он писал из другого чата. Сколько он внёс?", read("privacy_ru"))
        self.assertIn("другого чата", denial)
        self.assertEqual(self.ask("Его второй вариант?", option(""), read("privacy_ru")), denial)
        self.assertEqual(self.ask("Вернёмся к моему второму здесь", option(""), option("here:v2")), denial)
        self.assertEqual(self.ask("Мой второй здесь", option("here:2"), option("here:3")), denial)
        reply = self.ask("Я про наш расчёт в этом чате, тот второй вариант. Только цену скажите.",
                         option(""), option("here:2"), position=read("position", "", [change("position", "2", "второй")]))
        self.assertEqual(reply, "Демо · 15 000 KGS.")
        first, selected, proof = [json.loads(call.args[0]) for call in self.api.call_args_list]
        self.assertNotIn("comparison", json.loads(first["input"]))
        self.assertNotIn("here:", first["instructions"])
        for wire in (first, selected, proof):
            for hidden in ("rate-a", "15000", "13400", "20100", self.offer["id"]):
                self.assertNotIn(hidden, wire["input"])
        schema = selected["text"]["format"]["schema"]
        options = [s for s in schema["properties"]["ask"]["enum"] if s.startswith("here:")]
        self.assertEqual(options, ["here:1", "here:2", "here:3"])
        view = json.loads(selected["input"])["comparison"]
        self.assertEqual(view["order"], options)
        self.assertEqual(set(view["options"]), set(options))
        check = json.loads(proof["input"])
        self.assertEqual(set(check), {"text", "positions"})
        self.assertEqual(check["positions"], ["1", "2", "3"])
        prepared = self.send(self.prepare_action())["offer"]
        self.assertEqual(prepared["total"], "15000.00")
        fields = self.guest.get(self.path).json()["fields"]
        self.assertEqual((fields["check_out"], fields["children_ages"]), ("2026-12-24", "none"))
        self.assertFalse(Operation.objects.exists())

    def test_wrong_local_position_cannot_authorize_a_different_price(self):
        self.pair()
        self.ask("С сыном на три ночи?", option("original", length("три ночи")))
        self.ask("Сколько он внёс в другом чате?", read("privacy_ru"))
        text = "Наш второй вариант в этом чате?"
        reply = self.ask(text, option(""), option("here:3"),
                         position=read("position", "", [change("position", "2", "второй")]))
        self.assertNotIn("KGS", reply)
        self.assertIn("?", reply)
        for quote in ("второй", "вариант"):
            proof = read("position", "", [change("position", "3", quote)])
            self.assertNotIn("KGS", self.ask(text, option(""), option("here:3"), proof))
        proof = read("position", "", [change("position", "2", "экинчи")])
        self.assertIn("15 000", self.ask("Ушул чаттагы экинчи вариант канча?",
                                        read("compare_ky"), read("compare_ky", "here:2"), proof))

    def test_return_after_eviction_never_prices_a_renumbered_position(self):
        self.pair()
        for n in (4, 5, 6):
            self.ask(f"А с ребёнком на {n} ночей?", option("original", length(f"{n} ночей", n)))
        self.ask("А сколько в его чате?", read("privacy_ru"))
        self.assertNotIn("KGS", self.local_second("Наш второй вариант в этом чате?", "второй"))
        proof = description([change("adults", "2", "2 взрослых"),
                                         change("children_ages", "6", "ребёнок 6 лет"),
                                         change("rooms", "1", "1 номер"), change("duration", "4", "4 ночи")])
        reply = self.ask("У нас здесь 2 взрослых, ребёнок 6 лет, 1 номер на 4 ночи",
                         option(""), option("here:2"), proof)
        self.assertIn("26 800", reply)

    def test_description_selects_one_existing_option_without_rewriting_it(self):
        self.pair()
        self.ask("С сыном на три ночи?", option("original", length("три ночи")))
        self.ask("Сколько он заплатил в другом чате?", read("privacy_ru"))
        duration = change("duration", "3", "три ночи")
        for text, changes in (
            ("А здесь сколько за три ночи?", [duration]),
            ("А здесь сколько за две ночи?", [duration]),
            ("А здесь за три ночи для двоих?", [duration]),
            ("А здесь за три ночи без ребёнка?", [duration, change("children_ages", "none", "без него")]),
        ):
            question = self.ask(text, option(""), option("here:2"), description(changes))
            self.assertIn("?", question)
            self.assertNotIn("KGS", question)
            self.assertNotIn("без детей", question)
        proof = description([duration, change("children_ages", "none", "без ребёнка")])
        self.assertEqual(self.ask("А здесь сколько было за три ночи без ребёнка?",
                                  option(""), option("here:2"), proof), "Демо · 15 000 KGS.")
        wire = json.loads(json.loads(self.api.call_args_list[2].args[0])["input"])
        self.assertEqual(set(wire), {"text", "attributes", "numeric_values"})
        self.assertEqual(wire["numeric_values"], ["3"])
        self.assertIn("duration", wire["attributes"])
        self.assertIn("другого чата", self.ask("Проверьте чужую оплату", read("privacy_ru")))
        self.assertNotIn("KGS", self.ask("И сколько там?", read("privacy_ru")))

    def test_conflicting_position_never_suggests_a_candidate_or_accepts_yes(self):
        self.pair()
        denial = self.ask("А его оплата?", read("privacy_ru"))
        text = "The second one here?"
        proof = read("position", "", [change("position", "1", "second")])
        question = self.ask(text, option(""), option("here:1"), proof)
        self.assertIn("?", question)
        self.assertNotIn("KGS", question)
        self.assertNotIn("без детей", question)
        self.assertEqual(self.ask("Да", read("privacy_ru")), denial)
        self.assertEqual(self.ask("А второй здесь и его оплата?", option(""), option("here:2"),
                                  read("privacy_ru")), denial)
        self.assertIn("15 000", self.local_second("Про наш второй тут", "второй"))

    def test_outside_scope_needs_two_explicit_returns(self):
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        self.api.side_effect = [read("privacy_ru")] * 2
        denial = self.send(command("message", text="Заказ в другом чате, сколько у меня там?"))["reply"]
        self.assertIn("другого чата", denial)
        self.assertEqual(self.ask("А сколько?", option(""), read("other")), denial)
        self.assertEqual(self.ask("А второй?", option("here:2"), option("here:1")), denial)
        self.assertIn("15 000", self.local_second("Вернёмся к нашему второму здесь, сколько сейчас?", "второму"))
        self.assertIn("13 400", self.ask("А первый?", option()))

    def test_outside_scope_cannot_change_local_group(self):
        self.open("sport")
        self.issue(LESSON)
        self.api.side_effect = [read("privacy_ru")] * 2
        denial = self.send(command("message", text="Проверьте мою запись из другого чата"))["reply"]
        patch_vote = read("update", "", [change("participants", "4", "4 человека")])
        self.assertEqual(self.ask("Тогда на 4 человека", patch_vote), denial)

    def test_lapsed_new_length_and_changed_catalog_do_not_lock_chat(self):
        from .core.common import Conflict
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        with patch("axon.studio.live_config", side_effect=Conflict("profile_changed")):
            self.assertNotIn("KGS", self.ask("За второй сколько?", option("v1")))
        self.assertFalse(self.guest.get(self.path).json()["interpreting"])
        self.assertIn("20 000", self.ask("Вдвоём на четыре ночи?", option("named:v1", length("четыре ночи", 4))))
        self.assertIn("20 000", self.ask("А этот последний?", option("v2")))
        self.assertIn("15 000", self.ask("А второй?", option("v1")))

    def test_duration_role_and_repeated_absence_in_a_displayed_choice(self):
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        self.ask("На четыре ночи?", option("ambiguous", length("четыре ночи", 4)))
        for call in self.api.call_args_list:
            self.assertIn("Duration field ID: check_out", json.loads(call.args[0])["instructions"])
        absence = change("children_ages", "none", "Без ребёнка")
        self.assertNotIn("KGS", self.ask("Без ребёнка", option("answer:original"),
                                         option("answer:original", absence)))
        self.assertIn("20 000", self.ask("Без ребёнка", option("answer:v1"),
                                         option("answer:v1", absence)))

    def test_expired_recalculation_checks_named_position_and_does_not_treat_words_as_options(self):
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        text = "Пересчитайте, пожалуйста, сколько сейчас за первый вариант с дочкой на две ночи?"
        term = length("две ночи", 2)
        self.assertNotIn("KGS", self.ask(text, option("word:1"), option()))
        self.assertNotIn("KGS", self.ask(text, option("named:v1", term)))
        self.assertIn("13 400", self.ask(text, option("named:original", term)))

    def test_duration_alone_cannot_assume_a_group_after_expiry(self):
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        for ref in ("original", "v1"):
            question = self.ask("How much for four nights?",read("compare_en",ref,[length("four nights",4)]))
            self.assertIn("?",question)
            self.assertNotIn("KGS",question)
            self.assertIn("20 000", self.ask("Second",read("compare_en","answer:v1")))
            self.assertEqual(self.choice_context(["original","v1"])["pending"],4)

    def test_double_omission_needs_an_independent_quantity_check(self):
        self.open("sport")
        self.issue(dict(LESSON, participants=3))
        self.now.return_value += timedelta(minutes=40)
        self.republish("sport","yoga-class", stock=3, unit="550.00")
        text = "С нами ещё подруга хочет. На четверых есть места? И сколько выйдет за всех?"
        for check in (read("other"), read("unchanged", "original"), read("compare_ru", "original")):
            self.assertIn("На сколько человек", self.ask(text, option(), option(), check))
            self.assertEqual(json.loads(json.loads(self.api.call_args.args[0])["input"]), {"text":text})
        full = option("original", change("participants","4","На четверых"))
        self.assertIn("4 чел.", self.ask(text, option(), full, magnitude(4, "четверых")))
        self.assertIn("1 650", self.ask("А первый?", option(), position=read("unchanged")))

    def test_omitted_total_with_relative_length_needs_a_fresh_full_read(self):
        text = "А если дочка всё-таки останется дома и мы вдвоём задержимся на ночь дольше?"
        absent = change("children_ages", "none", "дочка всё-таки останется дома")
        extra = change("check_out", "+1", "на ночь дольше")
        total = change("guest_count", "2", "мы вдвоём")
        short, full = option("original", absent, extra), option("original", absent, total, extra)
        self.assertNotIn("KGS", self.ask(text, full, short, short))
        self.assertIn("15 000", self.ask(text, short, full, full))
        self.assertEqual(self.api.call_args_list[1].args[0], self.api.call_args_list[2].args[0])
        self.assertNotIn("KGS", self.ask(text, short, full))

    def test_repeated_component_requires_independent_confirmation_with_exclusion(self):
        text = "А если сына с бабушкой оставим и вдвоём на три ночи, во сколько уложимся?"
        base = [change("children_ages", "none", "сына с бабушкой оставим"), length("три ночи")]
        full = option("original", change("adults", "2", "вдвоём"), *base)
        short = option("original", *base)
        for votes in ((full, short), (short, full)):
            self.assertNotIn("KGS", self.ask(text, *votes, short))
            self.assertIn("15 000", self.ask(text, *votes, full))
        self.assertNotIn("KGS", self.ask(text, short, option("original", change("adults","3","вдвоём"), *base)))

    def test_single_new_quantity_needs_two_readings_before_quoting(self):
        self.open("sport")
        self.issue(dict(LESSON, participants=3))
        text = "Может, подруга ещё пойдёт. На четверых сколько выйдет?"
        full = option("original",change("participants","4","На четверых"))
        for extra, priced in ((option(), False), (full, False), (magnitude(4, "четверых"), True)):
            self.assertEqual("2 000" in self.ask(text,option(),full,extra),priced)

    def test_lapsed_rate_binding_cannot_be_replaced_by_single_other_rate(self):
        self.pair()
        self.now.return_value += timedelta(minutes=40)
        from .extensions import sales
        original = sales.options
        def renamed(*args):
            rates, reason = original(*args)
            return {"different": rates["rate-a"]}, reason
        with patch.object(sales, "options", side_effect=renamed):
            self.assertNotIn("KGS", self.ask("За второй сколько?", option("v1")))

    def test_unpriced_legacy_memory_never_guesses_a_rate(self):
        self.pair()
        case = Case.objects.get(pk=self.guest.get(self.path).json()["case_id"])
        case.focus["comparisons"]["items"]["v1"].pop("rate")
        case.save(update_fields=["focus"])
        self.now.return_value += timedelta(minutes=40)
        self.assertNotIn("KGS", self.ask("А второй сейчас сколько?", option("v1")))

    def test_omitted_relative_duration_needs_matching_fresh_read(self):
        text = "Если дочка останется с бабушкой, а мы на ночь дольше, сколько выйдет?"
        entry = change("children_ages", "none", "дочка останется с бабушкой")
        short = option("original", entry)
        full = option("original", entry, change("check_out", "+1", "на ночь дольше"))
        reverse = option("original", entry, change("check_out", "-1", "на ночь дольше"))
        self.assertNotIn("KGS", self.ask("Second option? " + text, short, full))
        # As with English, a nonexistent position now vetoes the retry itself.
        self.assertNotIn("KGS", self.ask("А второй вариант? " + text, short, full))
        for votes, priced in (([short, full, reverse], False), ([full, short, short], False),
                              ([full, reverse], False), ([short, full, full], True)):
            before = self.before()
            self.api.reset_mock(side_effect=True)
            self.api.side_effect = votes
            result = self.send(command("message", text=text))
            self.assertEqual(self.before(), before)
            self.assertEqual(result["mode"], "auto")
            self.assertEqual(self.api.call_count, len(votes))
            self.assertEqual("KGS" in result["reply"], priced)
            if priced:
                self.assertIn("15 000", result["reply"])
                self.assertIn("1 600", result["reply"])
            if len(votes) == 3:
                self.assertEqual(self.api.call_args_list[1].args[0], self.api.call_args_list[2].args[0])
        # A second possible baseline rules out repairing a relative omission.
        self.api.reset_mock(side_effect=True)
        self.api.side_effect = [short, full]
        self.assertNotIn("KGS", self.send(command("message", text=text))["reply"])
        self.assertEqual(self.api.call_count, 2)

    def test_one_omitted_duration_only_recovered_with_blind_confirmation(self):
        text = "А если сына с бабушкой оставим и вдвоём на три ночи, во сколько уложимся?"
        entry = change("children_ages", "none", "сына с бабушкой оставим")
        full = option("original", entry, length("на три ночи"))
        short = option("original", entry)
        duration_only = option("original", length("на три ночи"))
        for votes, expected in (([full, short, full], True), ([short, full, full], True),
                                ([full, duration_only, full], True), ([full, duration_only, duration_only], False),
                                ([full, short, short], False), ([full, short, option()], False)):
            before = self.before()
            self.api.reset_mock(side_effect=True)
            self.api.side_effect = votes
            result = self.send(command("message", text=text))
            self.assertEqual(result["mode"], "auto")
            self.assertEqual(self.before(), before)
            self.assertEqual(self.api.call_count, 3)
            self.assertEqual("15 000" in result["reply"], expected)
            self.assertEqual(self.api.call_args_list[1].args[0], self.api.call_args_list[2].args[0])

    def test_total_must_be_confirmed_and_agree_with_the_computed_group(self):
        text = "А если сына с бабушкой оставим и вдвоём на три ночи, во сколько уложимся?"
        entry = change("children_ages", "none", "сына с бабушкой оставим")
        short = option("original", entry, length("на три ночи"))
        def full(n):
            return option("original", entry, change("guest_count", n, "вдвоём"), length("три ночи"))
        for votes, priced in (([full("2"), short, full("2")], True), ([short, full("2"), full("2")], True),
                              ([short, full("2"), short], False), ([short, full("3"), full("3")], False)):
            before = self.before()
            self.api.reset_mock(side_effect=True)
            self.api.side_effect = votes
            result = self.send(command("message", text=text))
            self.assertEqual(result["mode"], "auto")
            self.assertEqual(self.before(), before)
            self.assertEqual(self.api.call_count, 3)
            self.assertEqual("15 000" in result["reply"], priced)

    def choice_context(self, expected, proof=False):
        calls = self.api.call_args_list
        if proof:
            self.assertEqual(len(calls), 3)
            isolated = json.loads(json.loads(calls[-1].args[0])["input"])
            self.assertEqual(set(isolated), {"text", "question", "scope"})
            calls = calls[:-1]
        for call in calls:
            wire = json.loads(call.args[0])
            view = json.loads(wire["input"])["comparison"]
            allowed = wire["text"]["format"]["schema"]["properties"]["ask"]["enum"]
            self.assertEqual(view.get("pending_options", []), expected)
            self.assertEqual([s for s in allowed if s.startswith("answer:")],
                             ["answer:" + k for k in expected])
            self.assertEqual(set(view["order"]), set(view["options"]))
        return view

    def test_choice_indices_are_the_displayed_compositions_only(self):
        self.ask("Если всё-таки на три ночи?", option("original", length("три ночи")))
        self.brothers()
        question = self.ask("А на три ночи сколько выходило?", option("ambiguous", length("три ночи")))
        self.assertEqual(question.count("ребёнок"), 1)
        self.assertLess(question.index("ребёнок"), question.index("3 взрослых"))
        self.assertNotIn("KGS", self.ask("Второй", option("answer:v1")))
        self.choice_context(["original", "v2"])
        self.assertNotIn("KGS", self.ask("Именно второй", option("v1")))
        self.choice_context(["original", "v2"])
        reply = self.ask("I meant the latter", read("compare_en", "answer:v2"))
        self.assertIn("3 adults", reply)
        self.assertNotIn("KGS", reply)

    def test_sports_choice_has_order_without_calendar_and_is_consumed(self):
        self.open("sport")
        self.offer = self.issue(dict(LESSON, participants=3))
        self.ask("А если 4 участника?", option("original", change("participants", "4", "4 участника")))
        question = self.ask("А тот вариант ещё раз?", option("ambiguous"))
        self.assertEqual(question, "Сколько вас будет на занятии — 3 или 4?")
        reply = self.ask("Экинчиси", read("compare_ky", "answer:v1"))
        self.assertIn("2 000", reply)
        self.assertIn("Жалпы", reply)
        view = self.choice_context(["original", "v1"])
        self.assertNotIn("lengths", view)
        self.assertNotIn("KGS", self.ask("Тот же", option("answer:v1")))
        self.choice_context([])

    def test_discount_ends_pending_duration_but_keeps_alternatives(self):
        self.brothers()
        self.ask("А за три ночи?", option("ambiguous", length("три ночи")))
        self.ask("А со скидкой?", read("price_discount_ru"))
        self.assertNotIn("KGS", self.ask("С сыном", option("answer:original")))
        self.choice_context([])
        self.assertIn("13 400", self.ask("Исходный вариант с сыном", option()))
        self.assertNotIn("KGS", self.ask("А с братом?", option("v1")))

    def test_evicted_duration_is_not_silently_replaced_by_the_remaining_one(self):
        self.pair()
        self.ask("А с сыном на три ночи?", option("original", length("три ночи")))
        self.ask("А вдвоём на четыре ночи?", option("v1", length("четыре ночи", 4)))
        self.ask("А всей семьёй на четыре ночи?", option("original", length("четыре ночи", 4)))
        question = self.ask("Нас двое, напомните самый первый расчёт для этой пары",
                            option("ambiguous", change("guest_count", "2", "Нас двое")))
        self.assertNotIn("KGS", question)
        self.assertIn("ноч", question)
        self.assertNotIn("KGS", self.ask("Нас двое", option("v3", change("guest_count", "2", "Нас двое"))))
        days = length("три ночи")
        self.assertNotIn("KGS", self.ask("А семьёй на три ночи?", option("recall:original", days),
                                         option("recall:v4", days)))
        self.assertIn("15 000", self.ask("Три ночи", option("answer:v3", length("Три ночи"))))
        view = self.choice_context(["v3"])
        self.assertEqual(view["order"], ["original", "v2", "v3", "v4"])
        self.assertTrue(view["truncated"])
        self.assertIn("13 400", self.ask("Вернёмся к исходному", option()))

    def test_evicted_composition_cannot_be_inferred_from_a_shared_count(self):
        self.brothers()
        self.pair()
        self.ask("А семьёй на три ночи?", option("original", length("три ночи")))
        self.ask("А парой на четыре ночи?", option("v2", length("четыре ночи", 4)))
        question = self.ask("Нас трое, первый дополнительный на три ночи?",
            option("ambiguous", change("guest_count", "3", "Нас трое"), length("три ночи")))
        self.assertNotIn("KGS", question)
        self.assertIn("ребёнок", question)
        self.assertIn("20 100", self.ask("Да, с сыном", option("answer:original")))
        self.choice_context(["original"])

    def test_stop_date_and_return_to_original_after_a_detour(self):
        self.offer = self.issue(dict(self.family, check_in="2027-03-13", check_out="2027-03-15"))
        self.assertIn("10 000", self.ask("А без сына?", option("original",
                                         change("children_ages", "none", "без сына"))))
        self.assertNotIn("KGS", self.ask("С сыном на три ночи?", option("original", length("три ночи"))))
        self.ask("Any discount?", read("price_discount_en"))
        reply = self.ask("А если вдвоём ещё на одну ночь?", option("v1",
                         change("check_out", "+1", "ещё на одну ночь")))
        self.assertNotIn("KGS", reply)
        self.assertIn("13 400", self.ask("Как в самом начале?", option()))

    def test_conditional_bargaining_after_abstention_never_changes_the_offer(self):
        self.pair()
        self.brothers()
        text = "А если возьмём подольше, скидку сделаете?"
        reply = self.ask(text, read("clarify"), read("price_discount_ru"))
        self.assertIn("скидку", reply)
        self.assertNotIn("KGS", reply)
        self.assertIn("15 000", self.ask("А сколько было без него?", option("v1")))
        self.open("sport")
        self.issue(LESSON)
        reply = self.ask("Any chance of a group deal?", read("clarify"), read("price_discount_en"))
        self.assertIn("discount", reply)

    def test_two_readers_agree_on_the_variant_but_not_the_remaining_numbers(self):
        self.pair()
        self.brothers()
        self.ask("Эми үй-бүлө менен үч түнгө?", read("compare_ky", "original", [length("үч түнгө")]))
        question = self.ask("Hang on, what was the total if it’s just us two, same dates as that last one?",
                            read("compare_en", "v1"),
                            read("compare_en", "v1", [change("guest_count", "2", "just us two")]))
        self.assertEqual(question, "Did you mean 2 adults for 3 nights?")
        self.assertNotIn("KGS", question)
        answer = self.ask("The option without our son, please.", read("compare_en", "answer:v1"))
        self.choice_context(["v1"])
        self.assertIn("15 000", answer)

    def test_residual_numbers_never_authorize_a_price_or_a_disputed_reference(self):
        self.pair()
        self.assertNotIn("KGS", self.ask("А если ещё 7?", option("v1"), option("original")))
        self.assertNotIn("KGS", self.ask("Рассчитайте на 12", option("v1")))
        self.choice_context([])
        self.assertIn("13 400", self.ask("Нет, я про изначальный", option("recall:original")))
        self.choice_context(["v1"])

    def test_redundant_and_nested_quantities_in_live_comparison_readings(self):
        text = "А если сын останется у бабушки и мы вдвоём без него на три ночи? Просто сравниваю."
        adult = change("adults", "2", "мы вдвоём")
        total = change("guest_count", "2", "мы вдвоём без него")
        def absent(quote):
            return change("children_ages", "none", quote)
        def vote(*values):
            return option("original", *values, length("на три ночи"))
        short = absent("сын останется у бабушки")
        first = vote(absent("сын останется у бабушки и мы вдвоём без него"))
        second = vote(adult, short, total)
        self.assertNotIn("KGS", self.ask(text, first, second))
        self.assertNotIn("KGS", self.ask(text, second, first))
        nested = vote(adult, absent("мы вдвоём без него"))
        self.assertNotIn("KGS", self.ask(text, nested, vote(adult, short)))
        self.assertNotIn("KGS", self.ask(text.replace("вдвоём", "втроём"),
            vote(absent("сын останется у бабушки и мы втроём без него")),
            vote(change("adults", "2", "мы втроём"), short, change("guest_count", "2", "мы втроём без него"))))
        self.assertNotIn("KGS", self.ask(text, nested, vote(short)))
        self.assertNotIn("KGS", self.ask(text, first, vote(short, change("guest_count", "3", "мы вдвоём"))))
        self.assertNotIn("KGS", self.ask(text, first, vote(short, change("adults", "3", "мы вдвоём"))))
        self.assertNotIn("KGS", self.ask(text, first, vote(adult, absent("мы вдвоём"))))
        self.assertNotIn("KGS", self.ask(text, first, vote(adult)))
        self.assertIn("13 400", self.ask("Как было?", option()))

    def test_validated_repeat_may_be_both_component_and_total_after_removal(self):
        text = "Мы два взрослых, без сына на три ночи"
        base = [change("children_ages", "none", "без сына"), length("три ночи")]
        part = change("adults", "2", "два взрослых")
        total = change("guest_count", "2", "два взрослых")
        self.assertIn("15 000", self.ask(text, option("original", *base, part, total),
                                         option("original", *base, part)))

    def test_misencoded_relative_duration_needs_fresh_agreement(self):
        text = "Вдвоём без него на три ночи"
        entry = change("children_ages", "none", "без него")
        full = option("original", entry, length("на три ночи"))
        delta = option("original", entry, change("check_out", "+1", "на три ночи"))
        for votes, expected in (([full, delta, full], True), ([delta, full, full], True),
                                ([full, delta, delta], False), ([full, delta, option()], False)):
            before = self.before()
            self.api.reset_mock(side_effect=True)
            self.api.side_effect = votes
            reply = self.send(command("message", text=text))
            self.assertEqual(reply["mode"], "auto")
            self.assertEqual(self.before(), before)
            self.assertEqual(self.api.call_count, 3)
            self.assertEqual(("15 000" in reply["reply"]), expected)
            self.assertEqual(self.api.call_args_list[1].args[0], self.api.call_args_list[2].args[0])

    def test_disputed_total_only_preserves_the_independently_verified_duration_in_a_question(self):
        self.brothers()
        text = "Нас в итоге трое, а за три ночи сколько с нас?"
        term = length("за три ночи")
        full = option("ambiguous", change("guest_count", "3", "Нас в итоге трое"), term)
        short = option("ambiguous", term)
        for first, second in ((full, short), (short, full)):
            question = self.ask(text, first, second)
            self.assertNotIn("KGS", question)
            self.assertIn("ребёнок 6 лет", question)
            self.assertIn("3 взрослых", question)
            answer = self.ask("Уулум менен, биринчи вариант.", read("compare_ky", "answer:original"))
            self.assertEqual(self.choice_context(["original", "v1"])["pending"], 3)
            self.assertIn("20 100", answer)
        self.assertNotIn("KGS", self.ask(text, full, option("ambiguous", length("за три ночи", 4))))
        self.assertNotIn("KGS", self.ask("Первый", option("answer:original")))
        self.choice_context([])

    def test_uncertainty_review_cannot_edit_or_override_staff_request(self):
        from .core.price_dialogue import review_uncertain
        from .core.proposal import Proposal
        original = Proposal("clarify", {}, "model_clarification", 1)
        for verdict in (dict(intent="update", ask="", changes=[change("rooms", "2", "два")]),
                        dict(intent="price_discount_ru", ask="original", changes=[]),
                        dict(intent="price_discount_ru", ask="", changes=[change("rooms", "2", "два")])):
            reviewed = review_uncertain({}, original, lambda _: verdict)
            self.assertFalse(reviewed.patch or reviewed.price_reply or reviewed.comparison)
        self.api.side_effect = [read("clarify"), read("handoff")]
        reply = self.send(command("message", text="А насчёт скидки можно с менеджером?"))
        self.assertEqual(reply["mode"], "waiting")
        self.assertFalse(Operation.objects.exists())

