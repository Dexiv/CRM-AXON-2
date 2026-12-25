"""Offline fault injection. Exercise both directions of a redundant reading through HTTP."""
import json
from unittest.mock import patch

import final45 as trial
from final45 import pilot, require


def run():
    original=pilot.Meter.request
    exercise=trial.exercise
    case=trial.cases()[0]
    target=case["turns"][1]["text"]
    seen=[]

    def read(meter,body,placeholder):
        require(not meter.live,"offline only")
        data=json.loads(json.loads(body)["input"])
        if data["text"]==target:
            # Omit the known number in the primary or verification reading.
            pos=sum(name==meter.provider for name in seen)
            seen.append(meter.provider)
            if pos==int(meter.provider=="openai"):
                changes=[c for c in meter.script["changes"] if c["field"]!="participants"]
                with patch.object(meter,"script",dict(meter.script,changes=changes)):
                    return original(meter,body,placeholder)
        return original(meter,body,placeholder)

    def assert_branch(c,admin,meter,row):
        error=exercise(c,admin,meter,row)
        require(not error and "known_repeat" in row["diagnostics"][1]["codes"],str(row["diagnostics"]))
        return error

    with patch.object(pilot.Meter,"request",read),patch.object(trial,"cases",lambda:[case]), \
            patch.object(trial,"exercise",assert_branch):
        trial.run("")
    require(sorted(seen)==sorted(list(trial.base.PANEL)*2),"two readings per adapter")


if __name__=="__main__":
    run()
