"""Read-only integrity checks for 0.29, using historical records for negative tests."""
from copy import deepcopy
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

import pilot29 as run
import recheck29 as review


class TrialIntegrity(TestCase):
    def test_reference_answers_are_offline_only(self):
        live = run.suite()
        offline = run.suite(True)
        count = 0
        for case in offline:
            for t in case["turns"]:
                self.assertTrue(t.pop("script"))
                count += 1
        self.assertEqual(offline, live)
        self.assertEqual((len(live), count), (9,34))
        self.assertEqual([c["id"] for c in live[4:]], list(run.REPEAT))
        self.assertFalse({t["text"] for c in live[:4] for t in c["turns"]}
                         & {t["text"] for c in run.cases() for t in c["turns"]})

    def test_frozen_plan_and_visible_scripts(self):
        saved = json.loads(run.LOCK.read_bytes())
        self.assertEqual(saved, dict(run.plan(),code=saved["code"]))
        self.assertEqual(saved["max_calls"], 102)
        self.assertTrue(run.frozen(saved["code"]))

    def test_new_data_cannot_reuse_an_existing_live_run(self):
        with patch.object(run,"TRIAL",run.LOCK), patch.object(run,"credentials") as credentials:
            with self.assertRaises(ValueError):
                run.run("--live")
        credentials.assert_not_called()

    def test_selected_baseline_distinguishes_known_from_repeated(self):
        log = json.loads((run.OUT/"trial28-repeat.json").read_bytes())
        bank = run.suite()[4:]
        for n in run.PANEL:
            index = {r["id"]:r for r in log["rows"][n]}
            rows = [index[k] for k in run.REPEAT]
            scores = run.audit(n,log,rows,bank)
            self.assertEqual(scores["strict_passed"], 3 if n=="openai" else 4)
            self.assertTrue(scores["long_return"]["strict"])
            self.assertEqual(scores["staff_planned"],2)
            self.assertEqual(scores["staff_confirmed"],1 if n=="openai" else 2)
            self.assertEqual(scores["staff"]["apparel_28_b/3"],
                             "unreached" if n=="openai" else "confirmed")
            self.assertEqual(scores["asked_known"],0)
            for corrupt in ("fourth_call", "wrong_provider", "wrong_position"):
                changed = deepcopy(rows)
                first = changed[0]["turns"][0]
                if corrupt == "fourth_call":
                    first["calls"] = first["calls"][:1]*4
                elif corrupt == "wrong_provider":
                    first["calls"][0]["resolved_model"] = "other"
                else:
                    changed.reverse()
                with self.subTest(corrupt=corrupt), self.assertRaises(ValueError):
                    run.audit(n,log,changed,bank)

    def test_unreached_handoff_cannot_count_as_success(self):
        new = run.suite()[:4]
        for provider in run.PANEL:
            empty = run.summarize(provider,new,[])
            self.assertEqual((empty["strict_passed"],empty["staff_confirmed"]), (0,0))
            self.assertEqual(empty["staff_planned"],1)
            self.assertFalse(empty["complete"])
            self.assertIsNone(empty["billing"]["total_usd"])
            self.assertEqual(list(empty["staff"].values()), ["unreached"])

    def test_first_report_counts_all_119_calls_including_truncation(self):
        saved = json.loads(run.SUMMARY.read_bytes())
        self.assertEqual(saved, run.report())
        total = sum(saved["diagnostics"][n]["billing"]["calls"] for n in run.PANEL)
        self.assertEqual(total,119)
        for name in run.PANEL:
            group = saved["results"][name]
            self.assertEqual(sum(v["planned"] for v in group.values()), 9)
            self.assertEqual(sum(v["strict_passed"] for v in group.values()), 7)
            self.assertEqual(sum(v["staff_confirmed"] for v in group.values()), 3)
            self.assertEqual(sum(v["skipped_turns"] for v in group.values()), 1)
        self.assertEqual(saved["results"]["anthropic"]["new"]["unexpected_handoff_with_api_error"],1)

    def test_review_does_not_relabel_a_repeat_or_reset_spending(self):
        plan = json.loads(review.LOCK.read_bytes())
        self.assertEqual(plan,dict(review.plan(),code=plan["code"]))
        self.assertTrue(run.frozen(plan["code"]))
        index = {c["id"]:c for c in run.suite()}
        self.assertEqual(review.suite(),[index[k] for k in plan["ids"]])
        prior = run.report()
        used = sum(Decimal(d["billing"]["known_usd"]) for d in prior["diagnostics"].values())
        self.assertLessEqual(used + sum(map(Decimal,plan["budget"].values())),Decimal("0.11"))
        for key in ("unknown","known_usd"):
            changed = deepcopy(prior)
            changed["diagnostics"]["openai"]["billing"][key] = 1
            with self.subTest(key=key), patch.object(run,"report",return_value=changed), patch.object(
                    run,"SUMMARY") as summary:
                summary.read_bytes.return_value = json.dumps(changed).encode()
                with self.assertRaisesRegex(ValueError,"combined budget"):
                    review.plan()

    def test_pairing_is_by_dialogue_id_not_original_position(self):
        first = run.report()
        comparison = json.loads(review.SUMMARY.read_bytes())
        self.assertEqual(comparison["cases"], list(review.IDS))
        for provider in run.PANEL:
            grouped = first["results"][provider]
            before = grouped["new"]["strict_by_case"] | grouped["repeat"]["strict_by_case"]
            previous = comparison["previous"][provider]
            current = comparison["results"][provider]
            self.assertEqual(previous["strict_by_case"], {k:before[k] for k in review.IDS})
            self.assertEqual(set(current["strict_by_case"]), set(review.IDS))
            self.assertEqual(previous["planned_turns"],current["planned_turns"])
            self.assertNotIn("independent_cases", current)

    def test_review_rejects_changed_offer_without_hiding_failed_baseline(self):
        raw = json.loads(review.TRIAL.read_bytes())
        first = raw["rows"]["openai"][0]
        self.assertEqual(first["id"], "hotel_29_earlier_arrival")
        self.assertEqual([t["quote_kgs"] for t in first["turns"]],[None,"10000.00","20000.00"])
        first["turns"][2]["quote_kgs"] = "10000.00"
        with patch.object(review,"TRIAL") as trial:
            trial.read_bytes.return_value = json.dumps(raw).encode()
            with self.assertRaisesRegex(ValueError,"price mismatch"):
                review.report()
