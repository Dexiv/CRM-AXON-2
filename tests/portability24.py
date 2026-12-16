"""No providers. Check question choice outside both sales adapters."""
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import patch

from pilot24 import OUT, pilot, require, measure
from release24 import FINAL as CODE


def dialogue(profile, steps):
    facts = {}
    turns = []
    for text, key, value, asked, stage, reply in steps:
        facts[key] = value
        raw = str(value).lower() if type(value) is bool else str(value)
        change = dict(field=key, value=raw, evidence=text)
        turn = dict(text=text, facts=facts.copy(), stage=stage, mode="auto", ask=[asked],
                    script=dict(intent="update", changes=[change], ask=""))
        if reply:
            turn["reply_to_turn"] = reply
        turns.append(turn)
    return dict(id=profile + "_24_switch", profile=profile, turns=turns)


def run():
    require(pilot.code_hash() == CODE, "wrong version")
    plans = [
        dialogue("apparel", [
            ("Худи", "item", "Худи", "size", "selection", None),
            ("2 штуки", "quantity", 2, "color", "selection", None),
            ("M", "size", "M", "color", "selection", 1),
            ("Синий", "color", "Синий", "fulfillment", "pickup_or_delivery", None)]),
        dialogue("florist", [
            ("Свадьба", "occasion", "Свадьба", "palette", "design", None),
            ("Без открытки", "add_card", False, "bouquets", "design", None),
            ("2", "bouquets", 2, "palette", "design", None),
            ("Белая", "palette", "Белая", "pickup_date", "collection", None)])]
    result = {}
    with patch("tools.pilot_meter.remote", side_effect=AssertionError("unexpected API")) as network, \
            pilot.database() as (admin, profiles, pg):
        require(profiles == pilot.APPROVED_PROFILES, "profile mismatch")
        for case in plans:
            meter = pilot.Meter("openai", None, budget=Decimal(0), max_calls=12, live=False)
            row = measure(case,admin,meter)
            turns = row["turns"]
            summary = [dict(asked=t["asked"], errors=t["errors"], stage=t["stage"],
                            mismatch=t.get("mismatch"), selection=t.get("question_selection")) for t in turns]
            require(row["passed"] and not meter.stop and turns[1]["question_selection"]["reason"] == "alternative",
                    str(summary))
            result[row["id"]] = summary
        network.assert_not_called()
    return dict(code=CODE, mode="offline", profiles=profiles, postgres=pg, plan=pilot.digest(plans),
                script=pilot.file_hash(Path(__file__)), results=result)


if __name__ == "__main__":
    data = run()
    target = OUT / "portability24-final.json"
    if target.exists():
        require(json.loads(target.read_bytes()) == data, "different portability result")
    else:
        with target.open("x", encoding="utf8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
    print(data["results"])