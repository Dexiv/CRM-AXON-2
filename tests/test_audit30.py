"""Validate the pre-registered contrasts and redacted trial, without provider access."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

import pilot30 as run
import recheck30 as review


class ContrastPlan(TestCase):
    def test_published_first_round_matches_observed_control_reach(self):
        saved = json.loads(run.SUMMARY.read_bytes())
        self.assertEqual(saved,run.report())
        scores = saved["results"]
        self.assertEqual(sum(x["billing"]["calls"] for x in scores.values()),114)
        for vendor,summary in scores.items():
            self.assertTrue(summary["long_return"]["strict"])
            self.assertEqual(summary["new"]["staff_confirmed"],1)
            self.assertEqual(summary["new"]["staff_planned"],1)
            self.assertTrue(summary["negative_controls"][run.UNKNOWN[0]]["paused"])
            self.assertEqual(summary["negative_controls"][run.UNKNOWN[1]] is None,vendor=="anthropic")
            self.assertEqual(summary["new"]["strict_passed"],5 if vendor=="openai" else 4)

    def test_review_uses_original_utterances_and_keeps_base_plan(self):
        manifest = json.loads(review.LOCK.read_bytes())
        self.assertEqual(manifest,dict(review.plan(),code=manifest["code"]))
        self.assertTrue(run.frozen(manifest["code"]))
        self.assertEqual(manifest["new"],0)
        self.assertEqual(manifest["output_cap"],{"openai":1024,"anthropic":2048})
        self.assertEqual(json.loads(run.LOCK.read_bytes())["output_cap"],1024)
        bank = {c["id"]:c for c in run.suite()}
        self.assertEqual(review.suite(),[bank[key] for key in manifest["ids"]])

    def test_review_requires_the_declared_ceiling_in_every_vendor_call(self):
        log = json.loads(review.TRIAL.read_bytes())
        altered = log["rows"]["anthropic"][0]["turns"][0]["calls"][0]
        self.assertEqual(altered.pop("output_cap"),2048)
        with patch.object(review,"TRIAL") as target:
            target.read_bytes.return_value = json.dumps(log).encode()
            with self.assertRaisesRegex(ValueError,"wrong token limit"):
                review.report()

    def test_review_compares_same_cases_and_does_not_count_earlier_calls_again(self):
        baseline = run.report()
        paired = json.loads(review.SUMMARY.read_bytes())
        self.assertEqual(paired["cases"],list(review.IDS))
        actual = 0
        for name in run.PANEL:
            first = baseline["results"][name]
            statuses = first["new"]["strict_by_case"] | first["controls"]["strict_by_case"]
            same = paired["previous"][name]
            self.assertEqual(same["strict_by_case"], {key:statuses[key] for key in review.IDS})
            after = paired["results"][name]
            self.assertEqual(after["planned_turns"],same["planned_turns"])
            actual += first["billing"]["calls"] + after["billing"]["calls"]
        raw = [json.loads(f.read_bytes()) for f in (run.TRIAL,review.TRIAL)]
        self.assertEqual(actual,sum(len(t["calls"]) for d in raw for rows in d["rows"].values()
                                    for r in rows for t in r["turns"]))

    def test_frozen_manifest_and_script_separation(self):
        saved = json.loads(run.LOCK.read_bytes())
        self.assertEqual(saved,dict(run.plan(),code=saved["code"]))
        self.assertTrue(run.frozen(saved["code"]))
        live = run.suite()
        offline = run.suite(True)
        for row in offline:
            for turn in row["turns"]:
                self.assertTrue(turn.pop("script"))
        self.assertEqual(live,offline)
        self.assertEqual((len(live),sum(len(c["turns"]) for c in live)),(9,34))
        self.assertEqual(live[-3]["turns"],live[-1]["turns"])
        self.assertEqual(saved["max_calls"],102)

    def test_pairs_have_matching_history_and_distinct_final_meaning(self):
        bank = run.suite()
        for positive,negative in ((bank[0],bank[1]),(bank[2],bank[3])):
            self.assertIn(negative["id"],run.UNKNOWN)
            self.assertEqual(positive["turns"][:2],negative["turns"][:2])
            self.assertEqual(positive["turns"][-1]["facts"]["children_ages"],"none")
            last = negative["turns"][-1]
            self.assertEqual(last["facts"],negative["turns"][1]["facts"])
            self.assertNotIn("children_ages",last["facts"])
            self.assertEqual((last["reaction"],last["ask"],last.get("quote_kgs")),("pause",[],None))

    def test_no_network_on_used_manifest(self):
        with patch.object(run,"TRIAL",run.LOCK),patch.object(run,"credentials") as keys:
            with self.assertRaises(ValueError):
                run.run("--live")
        keys.assert_not_called()

    def test_unreached_and_rejected_cannot_be_reported_as_a_successful_pause(self):
        turn = dict(mode="blocked",checks=[],mismatch=[],quote_kgs=None,interpretation=None)
        row = dict(id=run.UNKNOWN[0],turns=[turn,turn])
        for turns in ([turn,turn],[turn,turn,turn]):
            row["turns"] = turns
            self.assertIsNone(run.additional([row])["negative_controls"][row["id"]])
        row["turns"][-1] = dict(turn,mode="auto",mismatch=["children_ages"],quote_kgs="5.00")
        self.assertEqual(run.additional([row])["negative_controls"][row["id"]],
                         dict(unexpected_field=True,unexpected_quote=True,paused=False))

    def test_readers_are_counted_only_after_two_successful_checks(self):
        calls = [dict(verification=i>0,status="ok") for i in range(3)]
        checks = [dict(code=c) for c in ("statement_check","statement_verified")]
        row = dict(id="synthetic",turns=[dict(calls=calls,checks=checks)])
        self.assertEqual(run.additional([row])["statement_checks"]["statement_verified"],1)
        for wrong in (calls[:2],calls+[calls[-1]],calls[:2]+[dict(calls[-1],status="timeout")],
                      [calls[0],calls[0],calls[2]]):
            bad = deepcopy(row)
            bad["turns"][0]["calls"] = wrong
            with self.assertRaises(ValueError):
                run.additional([bad])
