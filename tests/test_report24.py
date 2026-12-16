"""The new hold is narrower than a generic acknowledgement."""
from copy import deepcopy
from unittest import TestCase

from report24 import confirmed_hold, pilot, plan, versions


class HoldCriteria(TestCase):
    def setUp(self):
        self.case = plan("new")[0][0]
        self.first, self.target = self.case["turns"][:2]
        self.check = {"phase":"verification", "code":"verified", "fields":[]}
        self.selection = {"default":"adults","reason":"no_safe_alternative"}
        self.audit = dict(kept_after_supplement=True, question_selection=self.selection,
                          deferred_question="adults", deferred_event="old", interpretation=dict(
                          requested="", verified_supplement=True, usage={"checks":[self.check]}))
        text = "Спасибо, учту. Остальные детали можно прислать, когда будет удобно."
        self.result = dict(missing=["adults","children_ages","rooms"], reply=text)
        self.messages = [dict(author="assistant",body=text)]

    def valid(self, **overrides):
        return pilot.valid_deferral(self.target, self.first["facts"], "old", "adults", self.audit,
                                   dict(self.result, **overrides), self.messages, profile="hotel")

    def test_complete_and_only_complete_obligations(self):
        self.assertTrue(self.valid())
        for bad in (["adults"], ["adults","adults"], ["adults","unknown"], ["adults","rooms"],
                    "adults", None, ["adults","children_ages","rooms","rooms"]):
            self.assertFalse(self.valid(missing=bad))
        self.assertFalse(self.valid(offer={"id":"simulated"}))

    def test_held_question_is_a_receipt_and_never_a_second_prompt(self):
        self.assertTrue(self.valid())
        self.messages.append(self.messages[0])
        self.assertFalse(self.valid())
        self.messages.pop()
        self.audit["asked"] = "adults"
        self.assertFalse(self.valid())

    def test_validation_and_provider_signal_both_required(self):
        self.audit["interpretation"]["requested"] = "adults"
        self.assertFalse(self.valid())
        self.audit["interpretation"]["requested"] = ""
        self.check["phase"] = "primary"
        self.assertFalse(self.valid())
        self.check["phase"] = "verification"
        self.audit["interpretation"]["verified_supplement"] = False
        self.assertFalse(self.valid())

    def test_recompute_confirmation_from_redacted_transcript(self):
        current = dict(deferred_question="adults", asked=None, requested="", verified_supplement=True,
                       question_selection=self.selection, mode="auto", quote_kgs=None,
                       interpretation="model_fields", calls=[{"verification":True}],
                       checks=[self.check], remaining_on_hold=self.result["missing"])
        def verify(turn):
            confirmed_hold(turn,self.target,{"asked":"adults"},self.case)
        verify(current)
        for k,v in (("calls",[{"verification":False}]), ("checks",[]), ("asked","rooms"),
                    ("remaining_on_hold",["adults","rooms"]), ("requested","children_ages"), ("requested",None)):
            with self.subTest(field=k), self.assertRaises(ValueError):
                verify(dict(current,**{k:v}))

    def test_cannot_disguise_a_multiple_field_hold_as_an_ordinary_one(self):
        from report24 import decisions
        case = deepcopy(self.case)
        case["turns"] = [self.target]
        turn = dict(deferred_question="adults", asked=None, verified_supplement=True,
                    kept_after_supplement=False, errors=[], remaining_on_hold=None, question_selection=None)
        with self.assertRaisesRegex(ValueError, "ordinary hold"):
            decisions([dict(turns=[turn])], [case])

    def test_changed_expected_fact_does_not_count_as_an_addition(self):
        self.target = deepcopy(self.target)
        self.target["facts"]["check_in"] = "2027-04-17"
        self.assertFalse(self.valid())

    def test_legacy_references_have_unchanged_rows(self):
        for group, count in (("repeat",8),("trial20",20)):
            _, data = versions(group)
            self.assertEqual([len(v) for v in data["rows"].values()],[count,count])