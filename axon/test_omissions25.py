"""3.2.1–5. Omission recovery may add one verified field only during intake."""
from copy import deepcopy
from functools import partial
import json
from unittest import TestCase
from unittest.mock import patch

from .core import model_transport as transport, reasoning, validation_trace
from .test_extraction24 import profile_packet
from .test_reasoning import request, change, update


def empty(intent="clarify", ask=""):
    return dict(intent=intent, ask=ask, changes=[])


class OmissionTests(TestCase):
    def read(self, packet, *answers):
        sent = []
        snapshot = deepcopy(packet)

        def offline(data, *, verification=False):
            message, fields = transport._request(data, "offline", verification=verification)
            sent.append(json.loads(message))
            raw = answers[len(sent)-1]
            if isinstance(raw, Exception):
                raise raw
            return transport._proposal(raw, data, fields)

        with patch.object(transport, "_invoke", side_effect=offline), validation_trace.capture(packet) as trace:
            outcome = reasoning.interpret(packet, transport.propose, priced=True,
                verify=partial(transport.review, complete=True), omission_readers=(
                    transport.check_omission, partial(transport.check_omission, challenge=True)))
        self.assertEqual(len(sent), len(answers))
        self.assertEqual(packet, snapshot)
        self.assertLessEqual(len(sent), 3)
        return outcome, sent, trace

    def test_absence_after_an_unanswered_question_is_read_blind_twice(self):
        text = "И ещё, балдар болбойт."
        packet = profile_packet("hotel", text, {"category":"Twin", "rooms":3},
                                "check_in", ["check_in","check_out","adults","children_ages"])
        addition = update(change("children_ages", "none", text))
        for key in ("check_in","children_ages",""):
            result, sent, trace = self.read(packet, empty(ask=key), addition, addition)
            self.assertEqual(result.patch, {"children_ages":"none"})
            self.assertEqual(result.ask,"")
            self.assertEqual(trace[-1]["code"], "omission_recovered")
            self.assertNotEqual(sent[1]["instructions"],sent[2]["instructions"])
            self.assertEqual(sent[1]["input"], sent[2]["input"])
            for body in sent[1:]:
                view = json.loads(body["input"])
                self.assertFalse(set(view) & {"missing","changes","ask","error","clarification","origin"})
                self.assertEqual(view["asked"],["check_in"])
                self.assertIn("ENTIRE current text",body["instructions"])

    def test_first_turn_choice_and_generic_boolean(self):
        for packet,key,raw,expected in (
            (profile_packet("sport","Йогага жазылсак дейбиз.",{},"",["kind","service","participants"]),
             "service","yoga","yoga"),
            (request("Без упаковки."),"wrap","false",False)):
            fact = update(change(key,raw,packet["text"]))
            result, _, _ = self.read(packet,empty(),fact,fact)
            self.assertEqual(result.patch,{key:expected})

    def test_clipped_negation_cannot_acquire_authority_on_either_read(self):
        for text, key, raw, shortened in (("Не Twin.", "category","Twin","Twin"),
                                        ("Без детей не поедем.", "children_ages","none","Без детей")):
            packet = profile_packet("hotel", text, {}, "", ["adults", "category", "children_ages"])
            short = update(change(key,raw,shortened))
            full = update(change(key,raw,text))
            for readings in ((short,), (full,short), (full,empty())):
                result, _, _ = self.read(packet,empty(ask="adults"),*readings)
                self.assertEqual((result.intent,result.ask,result.patch),("clarify","adults",{}))

    def test_literal_competitors_and_uncertain_question_never_probe(self):
        for text in ("yoga or swimming", "swimming vs yoga", "А если yoga?", "2", "⭐"):
            packet = profile_packet("sport",text,{},"",["kind","service","participants"])
            result, _, trace = self.read(packet,empty())
            self.assertEqual((result.patch,trace),({},[]))

    def test_anchored_and_final_field_are_not_candidates(self):
        for override in ({"origin":"ad"}, {"missing":["wrap"]},
                         {"clarification":{"text":"синий","asked":"color"}}):
            self.read({**request("Нет",asked=["color"]),**override}, empty())

    def test_no_overwrite_free_text_removal_or_multiple_fields(self):
        for proposal in (update(change("color","Синий","Синий")),
                         update(change("note","Синий","Синий")),
                         update(change("color",None,"Синий"))):
            result, _, _ = self.read(request("Синий",facts={"color":"Белый"}),empty(),proposal)
            self.assertFalse(result.patch)
        result, _, _ = self.read(request("Синий без упаковки"),empty(),
            update(change("color","Синий","Синий"),change("wrap","false","без упаковки")))
        self.assertFalse(result.patch)

    def test_disagreement_is_not_a_vote_and_transport_errors_stop(self):
        a = update(change("wrap","false","Без упаковки"))
        b = update(change("wrap","true","Без упаковки"))
        data = request("Без упаковки")
        result, _, _ = self.read(data,empty(ask="wrap"),a,b)
        self.assertEqual((result.ask,result.patch),("wrap",{}))
        for readings in ((TimeoutError(),), (a, TimeoutError())):
            result, _, _ = self.read(data,empty(),*readings)
            self.assertEqual((result.intent,result.patch),("handoff",{}))

    def test_control_intents_and_ordinary_updates_keep_their_budget(self):
        for intent in ("acknowledge","pause","handoff","scope_review"):
            self.read(request("Подождите"),empty(intent))
        fact = update(change("wrap","false","Без упаковки"))
        self.read(request("Без упаковки"),fact,fact)
        self.read(request("Без упаковки"),empty(),empty())
        fallback, _, _ = self.read(request("Уточните"),empty(ask="color"),empty(ask="wrap"))
        self.assertEqual((fallback.ask,fallback.patch),("color",{}))
