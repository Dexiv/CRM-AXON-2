"""Adversarial model suggestion after an independent update, with a real test DB."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import patch

from release24 import FINAL, OUT, pilot, pilot24, require, measure


def run():
    require(pilot.code_hash() == FINAL, "different code")
    case = deepcopy(pilot24.plan("new", True)[0][0])
    case["id"] = "hotel_24_binding"
    first, second, third = case["turns"]
    first["ask"] = second["ask"] = ["adults"]
    second["text"] = "Twin"
    second["script"].update(intent="update", ask="rooms")
    third["text"] = "2"
    third["facts"]["adults"] = 2
    third["script"]["changes"][0].update(value="2", evidence="2")
    results = {}
    with patch("tools.pilot_meter.remote", side_effect=AssertionError("unexpected API")) as network, \
            pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "unexpected configuration")
        for name in pilot24.PANEL:
            meter = pilot.Meter(name, None, live=False, max_calls=9, budget=Decimal(0))
            row = measure(case, admin, meter)
            results[name] = [{k: t.get(k) for k in ("asked", "requested", "question_selection",
                                                     "errors", "mismatch")} for t in row["turns"]]
            require(row["passed"] and not meter.stop and results[name][1]["requested"] == "rooms"
                    and results[name][1]["asked"] == "adults", str(results[name]))
        network.assert_not_called()
    return dict(code=FINAL, plan=pilot.digest(case), script=pilot.file_hash(Path(__file__)),
                mode="offline", profiles=profiles, postgres=postgres, results=results)


if __name__ == "__main__":
    data = run()
    path = OUT / "binding24.json"
    if path.exists():
        require(json.loads(path.read_bytes()) == data, "different results")
    else:
        with path.open("x", encoding="utf8") as stream:
            json.dump(data, stream, indent=2)
    print(data["results"])
