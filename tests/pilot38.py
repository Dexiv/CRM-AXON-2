"""Paired synthetic trial. Use the 0.37 protocol, with a new immutable plan."""
from collections import Counter
import json
import sys
from unittest.mock import patch

import pilot37 as previous
from pilot37 import FOLDER, OUT, base, pilot, require

LOCK, OFFLINE, TRIAL, REPORT = [OUT/(s+"38.json") for s in ("plan","offline","trial","report")]
BASELINE = "e3699373b0a09d8295002b855824366e31f71b2c850e319b19f71faef7afc8ab"
# Only used to script HTTP responses during local rehearsal.
DELTAS = {"sport_37_fewer":"-1N", "sport_37_add":"+1N",
          "sport_38_subtract":"-2N", "sport_38_add":"+2N"}


def suite():
    old = previous.suite()
    require(pilot.digest(old)==BASELINE,"control drift")
    fresh = json.loads((FOLDER/"fresh38.json").read_bytes())
    for c in fresh:
        require(c["profile"] in base.SECOND and c["count"] in (1,2) and 1<=len(c["turns"])<=2,"case")
        for t in c["turns"]:
            pilot.openai_provider._public_text(t["text"])
            require(t["intent"] in base.INTENTS and bool(t["fields"])==(t["intent"]=="change")
                    and (t["target"] is not None)==(t["intent"] in ("cancel","change"))
                    and (not t["target"] or 1<=t["target"]<=c["count"]),"target")
    bank = [dict(c,group="fresh38") for c in fresh]+old
    require(len(bank)==len({c["id"] for c in bank})==36,"size")
    return bank


def plan():
    meta = previous.plan()
    bank = suite()
    count = sum(len(c["turns"]) for c in bank)
    require(count==51,"turn count")
    meta["scripts"]["flow38.py"] = pilot.file_hash(FOLDER/"flow38.py")
    return dict(meta,bank=pilot.digest(bank),controls=BASELINE,journeys=pilot.file_hash(FOLDER/"journey38.json"),
                cases_per_model=len(bank),turns_per_model=count,max_calls_per_model=3*count,
                groups=dict(Counter(c["group"] for c in bank)))


def exercise(case,meter):
    if not meter.live and case["id"] == "hotel_38_by_departure":
        # The earlier date identifies the case. Only cite the actual shift.
        request = meter.request
        def cited(body, placeholder):
            for item in meter.script["changes"]:
                item["evidence"] = "bring check-in forward by one day"
            return request(body,placeholder)
        with patch.object(meter,"request",cited):
            return base_exercise(case,meter)
    if meter.live or case["id"] not in DELTAS:
        return base_exercise(case,meter)
    def rehearsal(spec):
        if spec["fields"]:
            return dict(spec,fields={"participants":DELTAS[case["id"]]})
        return spec
    with patch.object(previous,"rehearsal",rehearsal):
        return base_exercise(case,meter)


base_exercise = base.exercise


def run(mode):
    with patch.multiple(base, LOCK=LOCK, OFFLINE=OFFLINE, TRIAL=TRIAL, REPORT=REPORT,
                        plan=plan, suite=suite, exercise=exercise, turn=previous.turn, summary=previous.summary):
        if mode=="--report":
            trial = json.loads(TRIAL.read_bytes())
            meta = json.loads(LOCK.read_bytes())
            require(meta==plan() and all(trial[k]==v for k,v in meta.items()),"input drift")
            require(json.loads(REPORT.read_bytes())==base.report(trial),"report mismatch")
            print("Report verified")
        else:
            base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"],["--report"]),"unexpected options")
    run(sys.argv[1] if sys.argv[1:] else "")
