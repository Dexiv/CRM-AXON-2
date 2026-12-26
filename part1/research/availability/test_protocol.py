"""Fast offline checks for the measurement protocol itself; no DB or model required."""
import copy
import json
from pathlib import Path
import unittest
from xml.etree import ElementTree

import benchmark
import report

HERE = Path(__file__).resolve().parent


def obs(i, expected, actual):
    return dict(id=str(i), expected=expected, decision=actual, binding_ok=True,
                turns=[actual], evidence_errors=[], samples_ms=[1.0])


class MeasurementProtocol(unittest.TestCase):
    def test_no_answer_is_not_zero_risk(self):
        m = benchmark.metrics([obs(1,"available","handoff"),obs(2,"abstain","clarify")])
        self.assertIsNone(m["selective_error"]["value"])
        self.assertEqual((m["accuracy"]["n"],m["coverage"]["n"],m["unsafe_positive"]["n"]), (1,0,0))

    def test_unknown_and_sold_out_are_not_the_same_label(self):
        m = benchmark.metrics([obs(1,"unavailable","available"),obs(2,"abstain","available"),
                               obs(3,"available","unavailable"),obs(4,"abstain","not_routed")])
        self.assertEqual((m["unsafe_positive"]["n"],m["unsafe_positive"]["d"]), (2,3))
        self.assertEqual((m["selective_error"]["n"],m["selective_error"]["d"]), (3,3))
        self.assertEqual(m["routed"]["n"],3)
        self.assertEqual(m["accuracy"]["n"],0)

    def test_label_cannot_hide_a_query_for_different_rooms(self):
        row=obs(1,"available","available")
        row["binding_ok"]=False
        m=benchmark.metrics([row])
        self.assertEqual(m["binding_mismatches"],["1"])
        self.assertEqual(m["weakly_correct_with_bad_binding"],["1"])

    def test_manual_labels_survive_parsing_and_exploratory_data_stay_separate(self):
        main, extra = benchmark.cases(), benchmark.cases(True)
        self.assertEqual((len(main),len(extra)),(38,14))
        self.assertFalse({c["id"] for c in main} & {c["id"] for c in extra})
        same_request=[next(c for c in main if c["id"]==k) for k in ("S23","B01","R01")]
        self.assertEqual([c["expected"] for c in same_request],["available","unavailable","available"])
        self.assertTrue(all(c["expected_query"]==same_request[0]["expected_query"] for c in same_request))

    def test_artifacts_are_consistent_with_raw_observations_and_figure(self):
        result=json.loads((HERE/"results.json").read_text(encoding="utf-8"))
        report.validate_report(result)
        svg=ElementTree.fromstring(report.make_svg(result))
        self.assertTrue(svg.tag.endswith("svg"))
        bad=copy.deepcopy(result)
        bad["summary"]["live_local"]["unsafe_positive"]["n"] += 1
        with self.assertRaises(ValueError):
            report.validate_report(bad)

    def test_duplicates_are_not_independent_observations(self):
        result=json.loads((HERE/"results.json").read_text(encoding="utf-8"))
        result["observations"].append(result["observations"][0].copy())
        with self.assertRaises(ValueError):
            report.validate_report(result)

if __name__=="__main__":
    unittest.main()
