"""Offline sensitivity check. Re-run unchanged dialogues with three citation behaviours."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import patch

from pilot23 import measure, pilot, require
from recheck23 import FINAL, OUT


def run():
    require(pilot.code_hash() == FINAL, "different release")
    cases, version = pilot.read_suite("dialogue")
    original = pilot.digest(cases)
    selected = [(case, index) for case in cases for index, turn in enumerate(case["turns"])
                if len(turn["script"]["changes"]) == 1 and turn["script"]["changes"][0]["value"] is None
                and "," in turn["text"][len(turn["script"]["changes"][0]["evidence"]):]
                and turn["text"].startswith(turn["script"]["changes"][0]["evidence"])]
    require(len(selected) == 2, "changed examples")
    findings = {}
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "unexpected configuration")
        for case, index in selected:
            findings[case["id"]] = {}
            for mode in ("clipped", "repair", "full"):
                class OfflineReader(pilot.Meter):
                    def request(self, body, placeholder):
                        payload = json.loads(body)
                        packet = json.loads(payload["input"])
                        fix = (packet["text"] == case["turns"][index]["text"] and
                               (mode == "full" or mode == "repair" and
                                (packet.get("error") == "incomplete_withdrawal" or "missing" not in packet)))
                        proposed = deepcopy(self.script)
                        if fix:
                            proposed["changes"][0]["evidence"] = packet["text"]
                        with patch.object(self, "script", proposed):
                            return super().request(body, placeholder)

                meter = OfflineReader("openai", None, live=False, max_calls=30, budget=Decimal(0))
                row = measure(case, admin, meter)
                target = row["turns"][index]
                require(not meter.stop and all(not t["errors"] for t in row["turns"][:index]), "earlier error")
                if mode == "clipped":
                    require(not row["passed"] and target["mode"] == "waiting" and target["quote_kgs"] is None
                            and target["reason"] == "invalid_response"
                            and [c["code"] for c in target["checks"]] == ["incomplete_withdrawal"] * 2,
                            "unsafe withdrawal")
                else:
                    require(row["passed"] and target["checks"][-1]["code"] == "verified"
                            and len(target["calls"]) == (3 if mode == "repair" else 2), "incorrect recovery")
                findings[case["id"]][mode] = dict(passed=row["passed"], step=index + 1,
                    calls=len(target["calls"]), mode=target["mode"], checks=target["checks"])
    require(original == pilot.digest(cases) and pilot.code_hash() == FINAL, "modified input")
    return dict(code=FINAL, bank=original, data=version, profiles=profiles, postgres=postgres,
                script=pilot.file_hash(Path(__file__)), mode="offline", findings=findings)


if __name__ == "__main__":
    report = run()
    path = OUT.with_name("citation23.json")
    if path.exists():
        require(json.loads(path.read_bytes()) == report, "changed report")
    else:
        with path.open("x", encoding="utf8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
    print(report["findings"])