"""3.2.1, 3.2.3–5. Permission to clarify is never permission to commit."""
import json
from unittest import TestCase as Unit
from unittest.mock import patch

from django.test import TestCase, override_settings

from . import test_resolution30 as base, test_refusal30 as flow
from .core import model_transport, reasoning, topic_review, validation_trace
from .models import Audit, Offer, Operation
from .test_api import HOTEL, Lab, command
from .test_model_transport import answer, change, response

FIELD = base.FIELD
EMPTY = answer("clarify", [])
OTHER = answer("other", [])
REFUSAL = answer("withhold", [], FIELD)
RELATED = answer("related", [], FIELD)


class ReadOnly(Unit):
    read = base.Resolution.read

    def test_disagreement_can_identify_a_topic_but_not_a_fact_or_a_reply_binding(self):
        for votes, topic in (((base.REPORTED, OTHER), FIELD), ((OTHER,), ""),
                             ((flow.REFUSE, OTHER), ""), ((base.REPORTED, flow.REFUSE), "")):
            p = self.read(base.context(), EMPTY, *votes)
            self.assertEqual((p.topic, p.ask, p.patch, p.spans), (topic, "", {}, {}))
            if topic:
                self.assertEqual(self.codes, ["statement_check", "candidate_reported", "statement_abstained"])

    def test_last_field_has_no_write_path_even_if_reviewer_supplies_a_value(self):
        data = base.context() | dict(missing=[FIELD], asked=[FIELD])
        for vote, reason in ((base.REPORTED, "verification_failed"), (base.STAFF, "model_handoff"),
                             (OTHER, "model_clarification"), (answer("undecided", [], FIELD), "pause"),
                             (RELATED, "model_clarification"), (flow.REFUSE, "pause"),
                             (answer("related", [], "untrusted"), "verification_failed")):
            with validation_trace.capture(data):
                p = reasoning.interpret(data, lambda _: EMPTY, topic_reader=lambda _: vote)
            self.assertEqual((p.reason, p.patch, p.ask, p.withheld), (reason, {}, "", ""))
            self.assertEqual(p.topic, FIELD if vote == RELATED else "")
            self.assertEqual(p.attempts, 2)

    def test_no_anchor_no_inference(self):
        data = base.context() | dict(asked=[], missing=[FIELD])
        for changes in (dict(recent_guide=None), dict(guides={}), dict(origin="source"),
                        dict(clarification={"text":"x"}), dict(draft_quote=True), dict(text="42"),
                        dict(error="invalid_change"), dict(facts={FIELD:"none"})):
            packet = data | changes
            self.assertFalse(topic_review.anchors(packet))
            self.assertEqual(reasoning.interpret(packet, lambda _: EMPTY,
                             topic_reader=lambda _: self.fail()).attempts, 1)

    def test_mismatched_refusal_is_not_persisted(self):
        for vote in (OTHER, answer("undecided", [], FIELD), answer("withheld", [], "check_in"), RELATED):
            p = reasoning.interpret(base.context(), lambda _: REFUSAL, topic_reader=lambda _: vote)
            self.assertEqual((p.withheld, p.patch, p.reason), ("", {}, "pause"))

    def test_profile_without_codes_or_guides(self):
        data = base.context("I won't share the quantity.") | dict(missing=["quantity"], facts={},
            fields=[dict(id="quantity", type="number", title="Quantity", min=1, max=10)], asked=["quantity"],
            field_guidance={}, guides={})
        data.pop("recent_guide")
        p = reasoning.interpret(data, lambda _: answer("withhold", [], "quantity"),
                                topic_reader=lambda _: answer("withheld", [], "quantity"))
        self.assertEqual((p.withheld, p.patch, p.attempts), ("quantity", {}, 2))
        body, _ = model_transport._request(data, "mock", verification=topic_review.READ)
        self.assertEqual(set(json.loads(json.loads(body)["input"])), {"text", "fields", "field_guidance"})


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class LastQuestion(Lab, TestCase):
    case = flow.RefusalFlow.case
    turn = flow.RefusalFlow.turn
    guide = flow.RefusalFlow.guide

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="synthetic"))
        self.http = self.enterContext(patch.object(base.openai_provider, "_post"))
        config = self.admin.get(HOTEL).json()["config"]
        config["assistant"]["guides"] = {
            FIELD: dict(scope="Возраст детей", answers={"ru":"Укажите полные годы."})}
        self.configure(config)
        self.open()

    def last(self):
        fact = answer(changes=[change("check_in","2027-03-05","2027-03-05"),
            change("check_out","2027-03-07","2027-03-07"), change("adults","2","два взрослых"),
            change("rooms","1","один номер")])
        r = self.turn("С 2027-03-05 по 2027-03-07, два взрослых, один номер", fact, fact)
        self.assertEqual(r["missing"], [FIELD])
        self.assertEqual(self.case().focus["question"]["key"], FIELD)
        return self.case().fields

    def test_delivered_guide_without_a_consensus_allows_one_question_only(self):
        self.guide()
        self.turn(base.TEXT, EMPTY, base.REPORTED, OTHER)
        self.assertNotIn(FIELD, self.case().fields)
        self.assertEqual(self.case().focus["question"]["key"], FIELD)
        self.assertNotIn("clarification", self.case().focus["question"])
        self.assertFalse(Offer.objects.exists())

    def test_last_detail_one_question_then_explicit_answer(self):
        before = self.last()
        self.turn("С детьми всё немного иначе", EMPTY, RELATED)
        self.assertEqual(self.case().fields, before)
        self.assertFalse(Offer.objects.exists())
        self.assertNotIn("clarification", self.case().focus["question"])
        key = self.case().focus["question"]["event"]
        trace = Audit.objects.get(topic="case.command", payload__event=key).payload
        self.assertEqual((trace["interpretation"]["requested"], trace["suggested_clarification"]), ("", FIELD))
        packet = json.loads(json.loads(self.http.call_args_list[1].args[0])["input"])
        self.assertEqual(set(packet), {"text", "fields", "field_guidance"})
        explicit = answer(changes=[change(FIELD, "none", "Дети не едут")])
        result = self.turn("Дети не едут", explicit, explicit)
        self.assertEqual(result["offer"]["total"], "10000.00")
        self.assertFalse(Operation.objects.exists())

    def test_second_unclear_input_stops_loop_and_replay_is_inert(self):
        self.last()
        self.turn("С детьми всё немного иначе", EMPTY, RELATED)
        self.http.reset_mock()
        self.http.side_effect = [response(EMPTY)]
        event = command("message", text="Сложно сказать")
        self.assertEqual(self.send(event)["mode"], "waiting")
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.http.call_count, 1)
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_explicit_refusal_without_guide_needs_agreement(self):
        before = self.last()
        self.turn("Не хочу говорить про возраст детей", REFUSAL, flow.REFUSE)
        self.assertEqual(self.case().fields, before)
        self.assertNotIn("question", self.case().focus)
        self.assertEqual(self.case().focus["withheld"]["key"], FIELD)
        self.turn("Про детей пока сложно сказать", flow.ASK)
        self.assertNotIn("clarified", self.case().focus)
        self.assertNotIn("question", self.case().focus)
        self.assertFalse(Offer.objects.exists())

    def test_unconfirmed_refusal_disarms_only_the_old_prompt(self):
        before = self.last()
        self.turn("Возраста не скажу", REFUSAL, OTHER)
        self.assertNotIn("withheld", self.case().focus)
        self.assertNotIn("question", self.case().focus)
        self.turn("2", flow.ASK)
        self.assertEqual(self.case().fields, before)
        self.assertEqual(self.case().focus["question"]["key"], FIELD)
        self.assertEqual(json.loads(json.loads(self.http.call_args.args[0])["input"])["asked"], [])

    def test_staff_request_during_read_only_review_takes_priority(self):
        before = self.last()
        self.http.side_effect = [response(EMPTY), response(base.STAFF)]
        event = command("message", text="Про детей я менеджеру скажу, позовите его")
        self.assertEqual(self.send(event)["mode"], "waiting")
        self.assertEqual(self.case().fields, before)
        self.assertFalse(Offer.objects.exists())
