"""0.26. Adversarial checks for the offline scorer, no paid requests."""
from copy import deepcopy
from unittest import TestCase

import report26 as audit
from pilot26 import pilot, plan, PROFILES


class Audit26(TestCase):
    def setUp(self):
        self.case = plan("fresh")[0][0]
        self.target = self.case["turns"][1]
        key = self.target["consult"]
        self.answers = audit.CATALOG["hotel"][key]["answers"]
        self.turn = dict(guide=dict(field=key, language="ky", version="test",
                                   body_digest=pilot.digest(self.answers["ky"]),
                                   profile_digest=PROFILES["hotel"]),
                         mode="auto", interpretation="consultation", asked=None,
                         deferred_question=None, errors=[], mismatch=[], quote_kgs=None,
                         checks=[dict(code="guide_verified",phase="verification",fields=[key])],
                         calls=[dict(status="ok",verification=v) for v in (False,True)])

    def score(self, turn):
        return audit.topic(turn,self.target,self.case)

    def test_no_expected_outputs_in_live_scripts(self):
        for arm, count in (("fresh",8),("reference",15)):
            cases, meta = plan(arm)
            self.assertEqual(len(cases),count)
            self.assertEqual(pilot.digest(cases),meta["cases"])
            self.assertFalse(any("script" in t for c in cases for t in c["turns"]))

    def test_guides_require_matching_evidence(self):
        self.assertTrue(self.score(self.turn)["strict_pass"])
        for change in (lambda t:t.pop("guide"), lambda t:t.pop("checks"),
                       lambda t:t["guide"].update(body_digest="other"),
                       lambda t:t["guide"].update(profile_digest=PROFILES["sport"]),
                       lambda t:t["guide"].update(field="children_ages"),
                       lambda t:t["guide"].update(language="zz"),
                       lambda t:t.update(asked="rooms"), lambda t:t.update(quote_kgs=0),
                       lambda t:t.update(deferred_question="rooms"),
                       lambda t:t.update(mode="waiting"),lambda t:t["calls"].pop(),
                       lambda t:t["calls"][1].update(verification=False)):
            t = deepcopy(self.turn)
            change(t)
            with self.assertRaises((KeyError,ValueError)):
                self.score(t)

    def test_wrong_locale_not_a_strict_success(self):
        self.turn["guide"].update(language="ru", body_digest=pilot.digest(self.answers["ru"]))
        self.assertFalse(self.score(self.turn)["strict_pass"])

    def test_an_early_handoff_is_not_a_success(self):
        self.turn.pop("guide")
        self.turn.update(errors=["visible_reply"],mode="waiting")
        self.assertFalse(self.score(self.turn)["strict_pass"])

    def test_consultation_must_preserve_independent_facts(self):
        self.turn.update(errors=["fields"],mismatch=["rooms"])
        self.assertFalse(self.score(self.turn)["strict_pass"])

    def test_clean_history_stops_at_first_failed_turn_in_either_arm(self):
        def question(key, failed=False):
            return dict(asked=key,errors=["fields"] if failed else [],question_selection=None)
        def row(*turns):
            return [dict(id="sample",turns=turns)]
        cases = [dict(id="sample",turns=[dict(ask=["a","b"])]*3)]
        left = row(question("a"),question("a"),question("a"))
        right = row(question("a"),question("b"),question("b",True))
        result = audit.compare_questions(left,right,cases)
        self.assertEqual(result["summary"],dict(common_turns=2,unpaired=0,before_repeats=1,after_repeats=0))
        self.assertEqual(result["rows"]["sample/2"]["before"]["alternatives"],["b"])
        self.assertNotIn("sample/3",result["rows"])
        self.assertEqual(audit.compare_questions(left,[],cases)["summary"]["unpaired"],1)

    def test_unreached_replay_is_distinct_from_a_failed_replay(self):
        cases = [dict(id=x) for x in ("a","b","withdraw1","withdraw2")]
        primary = [dict(id="a",passed=True),dict(id="b",passed=False)]
        observed = [dict(id="a",passed=False)]
        result = audit.replay(primary,observed,cases)
        self.assertEqual(result["previous_passes"],{"a":False})
        self.assertEqual(result["previous_failures"],{"b":None})
        self.assertEqual(result["withdrawal"],{"withdraw1":None,"withdraw2":None})

    def test_prior_controls_evaluated_separately(self):
        cases, _ = plan("reference")
        before, _ = audit.report25.release25.plan()
        self.assertEqual(cases[:11],before[:11])
        self.assertEqual([c["turns"][0]["text"] for c in cases[11:]],
                         [c["turns"][0]["text"] for c in before[11:]])
        self.assertTrue(all(t["consult"] and not t["ask"] for c in cases[11:] for t in c["turns"]))
