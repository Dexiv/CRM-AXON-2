"""Offline audit invariants for AXON 0.25."""
from copy import deepcopy
from unittest import TestCase

import report25 as audit
from pilot25 import plan, VERSIONS
from pilot24 import pilot


class Validation25(TestCase):
    def test_same_live_panel_without_oracle_in_the_model_request(self):
        left, right = (plan(n)[0] for n in VERSIONS)
        self.assertEqual(left,right)
        self.assertEqual(len(left),15)
        self.assertEqual(sum(len(c["turns"]) for c in left),38)
        self.assertTrue(all("script" not in t for c in left for t in c["turns"]))
        for c in left[-4:]:
            self.assertEqual(c["turns"][0]["facts"],{})

    def test_recovery_requires_two_blind_checks_on_the_same_field(self):
        turn = dict(checks=[dict(phase="verification",code="omission_"+c,fields=[] if i==0 else ["x"])
                            for i,c in enumerate(("check","candidate","recovered"))],
                    calls=[dict(status="ok",verification=i>0) for i in range(3)],
                    interpretation="model_fields", requested="")
        self.assertEqual(audit.omissions(turn),"x")
        for change in (lambda t:t["calls"].pop(),
                       lambda t:t["checks"][2].update(fields=["y"]),
                       lambda t:t["checks"].pop(1),
                       lambda t:t["calls"][-1].update(status="output_limit"),
                       lambda t:t["calls"][1].update(verification=False)):
            bad = deepcopy(turn)
            change(bad)
            with self.assertRaises(ValueError):
                audit.omissions(bad)

    def test_cost_comes_from_usage_and_reserve(self):
        from decimal import Decimal
        price = dict(status="ok",input_tokens=400,output_tokens=10,cache_read_tokens=0,
                     cache_write_tokens=0,bytes=500,resolved_model=pilot.RATES["openai"][0],usd="0.000045")
        self.assertEqual(audit.cost("openai",[price],"0.04")["unknown"],0)
        with self.assertRaises(ValueError):
            audit.cost("openai",[dict(price,usd="0.000001")],"0.04")
        missing = dict(price,usd=None,status="transport_or_format_error",failure_code="timeout",
                       resolved_model=None,input_tokens=None,output_tokens=None,
                       cache_read_tokens=None,cache_write_tokens=None)
        self.assertGreater(Decimal(audit.cost("openai",[missing],"0.04")["reserve_usd"]),0)
        with self.assertRaises(ValueError):
            audit.cost("openai",[dict(missing,timeout_reserve_usd="0.000001")],"0.04")

    def test_cannot_count_a_diagnostic_without_a_successful_read(self):
        module = audit.probe25
        data,_ = audit.load(module.PATH)
        for mutation in (lambda r:r.update(calls=[]),
                         lambda r:r.update(passed=1),
                         lambda r:r["calls"][0].update(status="output_limit"),
                         lambda r:r["checks"][0].update(phase="primary"),
                         lambda r:r["checks"].pop()):
            corrupt = deepcopy(data)
            mutation(corrupt["rows"]["openai"][4])
            with self.assertRaises(ValueError):
                audit.check_probe("openai",corrupt,module.plan())

    def test_repeat_keeps_every_packet_and_adds_separate_controls(self):
        old = audit.probe25.plan()
        new = audit.challenge25.plan()
        self.assertEqual(new[:len(old)],old)
        self.assertEqual([bool(t["expected"]) for t in new[10:]],[True,True,False,False])
        for t in new:
            self.assertNotIn("card_note",{f["id"] for f in t["packet"]["fields"]})
