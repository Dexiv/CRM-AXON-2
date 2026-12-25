"""3.2.1, 3.2.3, 3.2.5. One unquoted addition must never reach the CRM."""
from copy import deepcopy
from functools import partial
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from .core import model_transport as model, openai_provider, reasoning, validation_trace
from .test_model_transport import answer, change, packet, response
from .test_quote_parts28 import hotel, stay


def apparel():
    return packet(text="Hi! Нужны две белые футболки.", asked=[], field_guidance={},
                  missing=["item", "size", "color", "quantity"],
                  fields=[dict(id="item", title="Товар", type="choice", values=["Футболка", "Худи"]),
                          dict(id="size", title="Размер", type="choice", values=["XS", "M"]),
                          dict(id="color", title="Цвет", type="choice", values=["Белый", "Синий"]),
                          dict(id="quantity", title="Количество", type="number", min=1, max=10)])


ITEM = change("item", "Футболка", "футболки")
COLOR = change("color", "Белый", "белые")
COUNT = change("quantity", "2", "две")
BLANK = change("size", "", "")
BAD = answer(changes=[ITEM, BLANK, COLOR, COUNT])
GOOD = answer(changes=[ITEM, COLOR, COUNT])
STAFF = answer("handoff", [])


class EmptyEvidenceRepair(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", AXON_OPENAI_API_KEY="mock", AXON_OPENAI_MODEL="test"))
        self.post = self.enterContext(patch.object(openai_provider, "_post"))

    def turn(self, data, *replies, priced=False):
        before = deepcopy(data)
        self.post.reset_mock()
        self.post.side_effect = [response(x) if isinstance(x, dict) else x for x in replies]
        with validation_trace.capture(data) as events:
            result = reasoning.interpret(data, model.propose, priced=priced,
                verify=partial(model.review, complete=priced, check_coverage=True))
        self.assertEqual(data, before)
        self.assertLessEqual(self.post.call_count, 3)
        self.assertEqual(self.post.call_count, len(replies))
        self.inputs = [json.loads(json.loads(call.args[0])["input"]) for call in self.post.call_args_list]
        self.codes = [event["code"] for event in events]
        return result

    def refused(self, data, *replies):
        result = self.turn(data, *replies)
        self.assertEqual((result.intent, result.patch, result.spans), ("handoff", {}, {}))
        return result

    def test_apparel_28_b_two_blind_readings_even_without_pricing(self):
        for value in ("", "untrusted-guess"):
            with self.subTest(value=value):
                data = apparel()
                initial = answer(changes=[ITEM, change("size", value, ""), COLOR, COUNT])
                result = self.turn(data, initial, answer(changes=[COUNT, ITEM, COLOR], ask="size"), GOOD)
                self.assertEqual(result.patch, {"quantity": 2, "item": "Футболка", "color": "Белый"})
                self.assertEqual(result.ask, "size")
                self.assertEqual(result.spans, {"quantity": (10, 13), "color": (14, 19), "item": (20, 28)})
                self.assertEqual(self.codes, ["invalid_change", "verified"])
                self.assertEqual(self.inputs[1], {**self.inputs[0], "error": "empty_evidence"})
                self.assertNotIn("error", self.inputs[2])
                for request in self.inputs[1:]:
                    self.assertEqual(request["fields"], self.inputs[0]["fields"])
                    self.assertNotIn("changes", request)
                    self.assertNotIn("untrusted-guess", str(request))

    def test_priced_hotel_keeps_saved_fact_and_checks_all_new_fields(self):
        data = hotel()
        data["fields"].extend([dict(id="children", title="Дети", type="number", min=0, max=10),
                               dict(id="note", title="Пожелание", type="text", max_length=100)])
        data["missing"].append("children")
        data["facts"] = {"note": "Тихий этаж"}
        bad = answer(changes=[*stay()["changes"], change("children", "0", "")])
        result = self.turn(data, bad, stay(), stay(), priced=True)
        self.assertEqual(result.patch, {"rooms": 1, "adults": 2})
        self.assertEqual(self.inputs[2]["facts"], data["facts"])
        self.assertEqual(self.codes[-1], "verified")

    def test_staff_request_at_either_primary_reading_wins(self):
        data = apparel()
        data["text"] += " Подключите менеджера."
        for replies in ((STAFF,), (BAD, STAFF), (BAD, answer("scope_review", []))):
            result = self.refused(data, *replies)
            self.assertEqual(result.reason, "case_scope_review" if replies[-1]["intent"] == "scope_review"
                             else "model_handoff")
        self.refused(data, BAD, GOOD, STAFF)

    def test_repair_cannot_drop_replace_or_add_a_field_or_switch_intent(self):
        for alternate in (answer(changes=[ITEM, COLOR]), answer(changes=[ITEM, COLOR, COUNT | {"value": "3"}]),
                          answer(changes=[ITEM, COLOR, COUNT, change("size", "XS", "Hi")]),
                          answer("clarify", [], "size"), answer("pause", [])):
            with self.subTest(alternate=alternate):
                self.refused(apparel(), BAD, alternate)
                self.assertIn("repair_conflict", self.codes)

    def test_no_third_vote_or_fourth_call_even_for_bad_quotes(self):
        for failure in (BAD, TimeoutError(), answer(changes=[ITEM, COLOR, COUNT | {"evidence": "absent"}])):
            self.refused(apparel(), BAD, failure)
            self.refused(apparel(), BAD, GOOD, failure)
        for disagreement in (answer(changes=[ITEM, COLOR]), answer(changes=[ITEM, COLOR, COUNT | {"value": "3"}]),
                             answer(changes=[ITEM, COLOR, COUNT | {"evidence": "Нужны"}])):
            self.refused(apparel(), BAD, GOOD, disagreement)
            self.assertIn(self.codes[-1], {"field_set_mismatch", "value_mismatch", "evidence_mismatch"})
        self.refused(apparel(), answer(changes=[BLANK, COLOR]), answer(changes=[COLOR]),
                     answer(changes=[COLOR | {"value": "Синий"}]))
        self.assertIn("value_mismatch", self.codes)

    def test_unrelated_invalid_responses_never_unlock_a_retry(self):
        for changes in ([BLANK], [ITEM, BLANK, COLOR | {"evidence": ""}], [ITEM, BLANK, ITEM],
                        [ITEM, BLANK | {"field": "item"}], [ITEM, BLANK | {"field": "hidden"}],
                        [ITEM, BLANK | {"value": None}], [ITEM, BLANK | {"extra": "unexpected"}],
                        [ITEM, BLANK, COUNT | {"value": "99"}], [ITEM, BLANK, COUNT | {"evidence": "absent"}],
                        [ITEM, BLANK, COLOR | {"evidence": "белые футболки"}]):
            with self.subTest(changes=changes):
                self.refused(apparel(), answer(changes=changes))
        self.refused(apparel(), answer(changes=[ITEM, BLANK], ask="size"))
        self.refused(apparel(), answer("handoff", changes=[ITEM, BLANK]))
        self.refused(apparel() | {"missing": ["item", "color", "quantity"]}, BAD)
        for facts in ({"size": "XS"}, {"quantity": 1}):
            data = apparel()
            data.update(facts=facts, missing=[k for k in data["missing"] if k not in facts])
            self.refused(data, BAD)

    def test_raw_provider_cannot_commit_an_unverified_subset(self):
        propose = Mock(side_effect=[BAD, GOOD])
        result = reasoning.interpret(apparel(), propose)
        self.assertEqual((result.intent, result.patch, propose.call_count), ("handoff", {}, 2))
        self.assertEqual(self.turn(apparel(), GOOD).intent, "update")
