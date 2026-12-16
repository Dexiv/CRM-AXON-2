"""Only the five untouched cases after an interrupted provider run. Keep the source immutable."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from getpass import GetPassWarning, getpass
import json
import os
from pathlib import Path
import sys
import warnings
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import model_pilot as pilot

SOURCE = ROOT / "outputs/pilot/live-0b0a19623227.json"
DEST = SOURCE.with_name("supplement21-0b0a19623227.json")
FINGERPRINT = "e9fc02a6ecf2019e71a082007908bea2c776ae959d2bacae0be37865ae717b29"


def plan():
    data = json.loads(SOURCE.read_bytes())
    cases, inputs = pilot.read_suite("trial20")
    if (pilot.file_hash(SOURCE) != FINGERPRINT or data["code"] != pilot.code_hash()
            or data["profiles"] != pilot.APPROVED_PROFILES or DEST.exists()
            or any(data[k] != v for k,v in inputs.items())
            or [row["id"] for row in data["rows"]["openai"]] != [c["id"] for c in cases[:15]]):
        raise ValueError("source or plan changed, or supplement already exists")
    return data, cases[15:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    data, cases = plan()
    print("unattempted", len(cases))
    if not args.live:
        return
    if not sys.stdin.isatty():
        parser.error("secure terminal required")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        key = getpass("OpenAI API key: ")
    if not key:
        parser.error("missing key")
    meter = pilot.Meter("openai", key, live=True, max_calls=54, budget=Decimal("0.020"))
    meter.timeout_allowance = 2
    rows = []
    with pilot.database() as (admin, profiles, postgres):
        if profiles != data["profiles"] or postgres != data["postgres"]:
            raise ValueError("environment changed")
        for case in cases:
            if meter.stop:
                break
            clock = pilot.DialogueClock()
            with patch("django.utils.timezone.now", new=clock), \
                 patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="pilot-only"), \
                 patch.object(pilot.openai_provider, "_post", new=meter.request):
                rows.append(pilot.dialogue(case, admin, meter, 1, clock=clock))
    plan()
    summary = pilot.summarize(rows, meter, cases, 1)
    with DEST.open("x", encoding="utf8") as stream:
        json.dump(dict(source=FINGERPRINT, code=data["code"], profiles=profiles, postgres=postgres,
                       time=datetime.now(timezone.utc).isoformat(), budget=str(meter.budget),
                       max_calls=meter.max_calls, script=pilot.file_hash(Path(__file__)),
                       summary=summary, rows=rows), stream, indent=2, ensure_ascii=False)
    print(len(rows), summary["passed"], meter.stop, summary["total_usd"])


if __name__ == "__main__":
    main()

