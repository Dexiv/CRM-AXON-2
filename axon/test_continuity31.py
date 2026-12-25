"""3.1.2, 3.2.1, 3.2.3–6. A refusal is neither a value nor a permanent lock."""
from datetime import timedelta
import json
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .models import Audit, CaseEvent, Message, Offer, Operation
from .test_api import HOTEL, Lab, accept, command
from .test_model_transport import answer, change, response
from . import test_refusal30 as refusal

KEY = refusal.KEY
DATES = [change("check_in", "2027-03-05", "2027-03-05"), change("check_out", "2027-03-07", "2027-03-07")]
ADULTS = change("adults", "2", "два взрослых")
ROOM = change("rooms", "1", "один номер")
NO_CHILDREN = change(KEY, "none", "Детей не будет")


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class RefusalContinuity(Lab, TestCase):
    case = refusal.RefusalFlow.case

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                    AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="synthetic"))
        self.http = self.enterContext(patch.object(openai_provider, "_post"))
        config = self.admin.get(HOTEL).json()["config"]
        config["assistant"]["guides"] = {
            KEY: dict(scope="Возраст детей", answers={"ru": "Укажите полные годы."}),
            "rooms": dict(scope="Количество комнат", answers={"ru": "Укажите общее число комнат."})}
        self.configure(config)
        self.open()

    def turn(self, text, *readings):
        self.http.reset_mock()
        self.http.side_effect = [response(item) for item in readings]
        event = command("message", text=text)
        result = self.send(event)
        case = self.case()
        self.assertEqual(result["mode"], "auto")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.http.call_count, len(readings))
        self.assertEqual(self.case().revision, case.revision)
        self.assertEqual(self.case().focus, case.focus)
        history = Message.objects.filter(conversation=case.conversation, event_id__startswith=event["event_id"])
        self.assertEqual(list(history.order_by("seq").values_list("author", flat=True)), ["client", "assistant"])
        self.trace = Audit.objects.get(topic="case.command", payload__event=event["event_id"]).payload
        self.packet = json.loads(json.loads(self.http.call_args_list[0].args[0])["input"])
        self.assertNotIn("withheld", self.packet)
        self.assertFalse(Operation.objects.exists())
        return result

    def add(self, text, *changes, ask=""):
        update = answer(changes=list(changes), ask=ask)
        return self.turn(text, update, update | {"ask": ""})

    def decline(self, *, adults=True):
        text = "С 2027-03-05 по 2027-03-07"
        self.add(text + (", два взрослых" if adults else ""), *DATES, *([ADULTS] if adults else []))
        self.initial = self.case().focus["question"]
        self.assertEqual(self.initial["key"], KEY if adults else "adults")
        guide = answer("consult", [], KEY + "@ru")
        self.turn("Как указывать возраст детей?", guide, guide)
        self.turn("Не хочу сообщать возраст детей", refusal.ASK, refusal.REFUSE, refusal.REFUSE)
        self.assertEqual(self.trace["withheld"], KEY)
        self.assertNotIn(KEY, self.case().fields)
        if not adults:
            self.assertEqual(self.case().focus["question"], self.initial)

    def still_missing(self, result):
        self.assertIn(KEY, result["missing"])
        self.assertNotIn(KEY, self.case().fields)
        self.assertNotEqual(self.trace.get("asked"), KEY)
        self.assertNotEqual(self.case().focus.get("question", {}).get("key"), KEY)
        self.assertNotIn(KEY, self.packet["asked"])
        self.assertFalse(Offer.objects.exists())
        if result["missing"] == [KEY]:
            self.assertNotIn("?", result["reply"])

    def test_two_independent_additions_then_voluntary_answer_and_single_consent(self):
        self.decline(adults=False)
        self.still_missing(self.add("два взрослых", ADULTS))
        self.assertEqual(self.case().focus["question"]["key"], "rooms")
        self.still_missing(self.add("один номер", ROOM))
        before = self.case().fields
        result = self.add("Детей не будет", NO_CHILDREN)
        self.assertNotIn(KEY, self.packet["asked"])
        self.assertEqual(self.case().fields, before | {KEY: "none"})
        offer = result["offer"]
        self.assertEqual((offer["rate_id"], offer["currency"], offer["total"]), ("rate-a", "KGS", "10000.00"))
        self.assertEqual(Offer.objects.count(), 1)
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        consent = accept(offer)
        self.assertEqual(self.send(consent)["stage"], "requested")
        self.assertTrue(self.send(consent)["duplicate"])
        self.assertEqual(CaseEvent.objects.filter(kind="consent").count(), 1)
        self.assertEqual(str(Operation.objects.get().offer_id), offer["id"])

    def test_pause_and_independent_guides_do_not_revive_declined_question(self):
        self.decline()
        stale = Message.objects.get(event_id=self.initial["event"] + "/assistant")
        guide = answer("consult", [], "rooms@ru")
        for text in ("Как указывать количество номеров?", "Как записать, сколько нужно комнат?"):
            self.now.return_value += timedelta(seconds=90)
            self.turn(text, guide, guide)
            self.assertEqual(self.packet["asked"], [])
            self.turn("Минутку", answer("pause", []))
        self.still_missing(self.add("один номер", ROOM))
        self.send(command("message", reply_to_seq=stale.seq, text="7"), 409)
        self.assertEqual(self.http.call_count, 2)
        self.assertNotIn(KEY, self.case().fields)

    def test_model_question_suggestion_cannot_override_verified_refusal(self):
        self.decline()
        self.still_missing(self.add("один номер", ROOM, ask=KEY))

    def test_form_submission_carries_same_refusal_as_text(self):
        self.decline()
        result = self.send(command("quote", fields={"rooms": 1}))
        self.assertEqual(result["missing"], [KEY])
        self.assertNotIn("?", result["reply"])
        self.assertNotIn("question", self.case().focus)
        self.assertFalse(Offer.objects.exists())

    def test_generic_profile_multiple_declines_survive_form_then_voluntary_answers(self):
        from .test_corrections import config, BASE, post
        cfg = config()
        cfg["assistant"]["question_order"] = ["room", "people", "day"]
        for data in [dict(action="create", template="general", revision=0),
                     dict(action="save", config=cfg, revision=1), dict(action="publish", revision=2)]:
            r = post(self.admin, BASE + "/profiles/test_flow", data)
            self.assertEqual(r.status_code, 200, r.content)
        self.open("test_flow")
        def update(**fields):
            return self.send(command("update", fields=fields, revision=self.case().revision))

        update(location="Центр")
        for key, text, fields in (("room", "Зал называть не буду", {"extra": False}),
                                  ("people", "Количество не скажу", {"day": "2027-02-10"})):
            self.assertEqual(self.case().focus["question"]["key"], key)
            self.turn(text, answer("withhold", [], key), answer("withheld", [], key))
            result = update(**fields)
        self.assertEqual(set(result["missing"]), {"room", "people"})
        self.assertNotIn("?", result["reply"])
        self.assertNotIn("submit", result["allowed"])
        self.assertNotIn("?", update(room="Малый")["reply"])
        self.assertIn("submit", update(people=3)["allowed"])
        self.assertNotIn("declined", self.case().focus)

    def test_voluntary_statement_after_pauses_can_complete_quote(self):
        self.decline()
        self.turn("Минуту", answer("pause", []))
        self.turn("Спасибо", answer("acknowledge", []))
        result = self.add("один номер. Детей не будет", ROOM, NO_CHILDREN)
        self.assertEqual(self.case().fields[KEY], "none")
        self.assertEqual(result["offer"]["total"], "10000.00")
        self.assertEqual(Offer.objects.count(), 1)

    def test_no_indefinite_deferral_after_original_fifteen_minutes(self):
        self.decline()
        self.now.return_value += timedelta(seconds=899)
        self.turn("Подождите, уточняю", answer("pause", []))
        self.now.return_value += timedelta(seconds=1)
        self.add("один номер", ROOM)
        self.assertEqual(self.trace["asked"], KEY)
        self.assertEqual(self.case().focus["question"]["key"], KEY)
        self.assertFalse(Offer.objects.exists())

    def test_normal_pause_does_not_suppress_required_question(self):
        self.add("С 2027-03-05 по 2027-03-07, два взрослых", *DATES, ADULTS)
        self.turn("Минутку", answer("pause", []))
        self.add("один номер", ROOM, ask=KEY)
        self.assertEqual(self.trace["asked"], KEY)
        self.assertNotIn(KEY, self.case().fields)
        self.assertFalse(Offer.objects.exists())
