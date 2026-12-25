"""Replay only cases with unchanged oracles. The old fee question moves to flow39."""
import json
import sys
from collections import Counter
from unittest.mock import patch

import pilot38 as old
from pilot38 import FOLDER, OUT, base, pilot, previous, require
from axon.core.consultation import topics

LOCK, OFFLINE, TRIAL, REPORT = [OUT/(s+"39.json") for s in ("plan","offline","trial","report")]
BASELINE = "ed91a959241ac890785c30bc0d5ff304a93d7e95226b2f7d0a1e7d9c773e8856"


def suite():
    controls = [s for s in old.suite() if s["id"] != "hotel_36_question"]
    require(pilot.digest(controls) == BASELINE, "control drift")
    return controls


def plan():
    bank = suite()
    meta = old.plan()
    require(sum(len(c["turns"]) for c in bank) == 50, "turn count")
    return dict(meta, bank=BASELINE, controls=BASELINE, cases_per_model=len(bank),
                turns_per_model=50, max_calls_per_model=150,
                groups=dict(Counter(c["group"] for c in bank)))


def exercise(case, meter):
    settings = json.loads(base.GUIDES.read_bytes())[case["profile"]]
    expected = topics({"guides":settings}, set(settings))
    request = meter.request

    def checked(body, placeholder):
        data = json.loads(json.loads(body)["input"])
        if data.get("guides") != expected:
            meter.stop = "invalid_packet"
            raise ValueError("guide drift")
        return request(body, placeholder)

    with patch.object(meter, "request", checked):
        return old.exercise(case, meter)


def run(mode):
    with patch.multiple(base, LOCK=LOCK, OFFLINE=OFFLINE, TRIAL=TRIAL, REPORT=REPORT,
                        plan=plan, suite=suite, exercise=exercise, turn=previous.turn,
                        PACKET=base.PACKET | {"guides"}, summary=previous.summary):
        if mode == "--report":
            trial = json.loads(TRIAL.read_bytes())
            meta = json.loads(LOCK.read_bytes())
            require(meta == plan() and all(trial[k] == v for k,v in meta.items()), "input drift")
            require(json.loads(REPORT.read_bytes()) == base.report(trial), "report mismatch")
            print("Report verified")
        else:
            base.run(mode)


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"],["--report"]), "unexpected options")
    run(sys.argv[1] if sys.argv[1:] else "")

