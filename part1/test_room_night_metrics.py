"""Independent synthetic expected sums; no external models or hotel data."""
from copy import deepcopy
import unittest
from room_night_metrics import aggregate, period

A, B = "2027-01-01", "2027-01-03"


def row(code, gross, supply, free, held, confirmed):
    return dict(code=code, total_units=gross, in_service_units=supply,
                out_of_service_units=gross-supply, free_units=free,
                held_units=held, confirmed_units=confirmed,
                expired_holds=99, cancelled_holds=99)


def fixture():
    return {"source":"local_demo", "status":"known", "arrival":A, "departure":B,
            "checked_at":"2026-12-26T12:00:00+00:00",
            "horizon":{"start":"2026-12-26","end":"2027-06-24"},
            "history":[{"id":"hidden","name":"guest"}],
            "days":[{"date":day,"categories":[
                row("standard_twin",2,2,1,0,1),
                row("standard_double",2,1,1,0,0),
                row("comfort",1,1,1-held,held,0),
                row("family",1,1,1,0,0),
            ]} for day,held in [(A,0),("2027-01-02",1)]]}


class Metrics(unittest.TestCase):
    def result(self, value):
        return aggregate(value, arrival=A, departure=B)

    def test_fixed_two_night_denominator_and_partition(self):
        r=self.result(fixture())
        self.assertEqual(r["status"],"known")
        self.assertEqual(r["counts"],{"gross":12,"supply":10,"out_of_service":2,"free":7,"held":1,"confirmed":2})
        self.assertEqual(r["confirmed_ratio"], .2)
        self.assertEqual(r["blocked_ratio"], .3)
        self.assertEqual(r["days"][1]["counts"]["held"],1)
        self.assertEqual(r["categories"][1]["counts"]["out_of_service"],2)
        self.assertEqual([d["date"] for d in r["days"]],[A,"2027-01-02"])
        self.assertIsNone(r["actual_occupancy_rate"])
        self.assertIsNone(r["revenue"])
        self.assertNotIn("hidden",str(r)); self.assertNotIn("history",r)

    def test_missing_or_non_local_is_unknown_never_zero(self):
        for evidence in ({}, {"source":"pms_snapshot"}, {"source":"local_demo","status":"unknown","reason":"source_limit"}):
            with self.subTest(evidence=evidence):
                r=self.result(evidence)
                self.assertEqual(r["status"],"unknown")
                self.assertIsNone(r["counts"]); self.assertIsNone(r["blocked_ratio"])
                self.assertIsNone(r["checked_at"]); self.assertFalse(r["days"])

    def test_zero_supply_known_has_null_ratios(self):
        evidence=fixture()
        for day in evidence["days"]:
            day["categories"]=[row(c["code"],c["total_units"],0,0,0,0) for c in day["categories"]]
        r=self.result(evidence)
        self.assertEqual(r["status"],"known")
        self.assertEqual(r["counts"]["supply"],0)
        self.assertEqual(r["counts"]["out_of_service"],12)
        self.assertIsNone(r["confirmed_ratio"]); self.assertIsNone(r["blocked_ratio"])

    def test_partial_and_corrupt_evidence_fail_closed(self):
        mutations = [
            lambda x:x["days"].pop(),
            lambda x:x["days"][0]["categories"].pop(),
            lambda x:x["days"][0]["categories"].append(deepcopy(x["days"][0]["categories"][0])),
            lambda x:x["days"][0]["categories"][0].update(free_units=3),
            lambda x:x["days"][0]["categories"][0].update(held_units=-1),
            lambda x:x["days"][0]["categories"][0].update(held_units=False),
            lambda x:x.update(arrival="2026-01-01"),
            lambda x:x.update(checked_at="2026-12-26T12:00:00"),
            lambda x:x["horizon"].update(end="2027-01-02"),
            lambda x:x["days"][1].update(date=A),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                value=fixture(); mutate(value)
                r=self.result(value)
                self.assertEqual(r["status"],"unknown")
                self.assertIsNone(r["counts"]); self.assertEqual(r["days"],[])

    def test_invalid_period_rejected(self):
        for a,b in [(A,A),(B,A),("2027-01-1",B),(A,"2027-02-01"),(A,"2027-02-30")]:
            with self.subTest(a=a,b=b),self.assertRaises(ValueError):period(a,b)


if __name__=="__main__":
    unittest.main()
