"""Complete the untouched suffix of the interrupted second pilot. No replay of paid calls."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from getpass import GetPassWarning, getpass
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import model_pilot as pilot

SOURCE = ROOT / "outputs/pilot/live-2e508fb14058.json"
DEST = SOURCE.with_name("continued-2e508fb14058.json")
SOURCE_HASH = "18be7be4134fc990e0fd2dafb1ca24755d26d5d998dd2092adb4db3cb5fa014a"


def plan():
    data = json.loads(SOURCE.read_bytes())
    cases, meta = pilot.read_suite("blind")
    previous = data["rows"]["openai"]
    if (pilot.file_hash(SOURCE) != SOURCE_HASH or data["code"] != pilot.code_hash()
            or data["profiles"] != pilot.APPROVED_PROFILES or data["blind_banks"] != meta["blind_banks"]
            or [r["id"] for r in previous] != [c["id"] for c in cases[:3]]
            or data["summary"][0]["stopped"] != "provider_error" or DEST.exists()):
        raise ValueError("source changed or continuation already present")
    return data, cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--finish", action="store_true", help="Only the last four unattempted scenarios")
    args = parser.parse_args()
    def inputs():
        if not args.finish:
            data, cases = plan()
            return data, cases, DEST, SOURCE_HASH
        digest = "25535d698fddc507c06b9a5ca11aa6164032ad129451ab70934963daee62ef67"
        data = json.loads(DEST.read_bytes())
        cases, meta = pilot.read_suite("blind")
        target = DEST.with_name("finished-2e508fb14058.json")
        if (pilot.file_hash(DEST) != digest or data["code"] != pilot.code_hash() or target.exists()
                or data["blind_banks"] != meta["blind_banks"] or data["profiles"] != pilot.APPROVED_PROFILES
                or [r["id"] for r in data["rows"]["openai"]] != [c["id"] for c in cases[:8]]):
            raise ValueError("unexpected prior run")
        return data, cases, target, digest
    data, cases, target, digest = inputs()
    remaining = cases[len(data["rows"]["openai"]):]
    print(len(remaining), "unattempted cases")
    if not args.live:
        return
    if not sys.stdin.isatty():
        parser.error("secure terminal required")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        key = getpass("OpenAI API key: ")
    if not key:
        parser.error("missing credential")
    meter = pilot.Meter("openai", key, live=True, max_calls=45 if args.finish else 99,
                        budget=Decimal("0.025" if args.finish else "0.055"))
    rows = []
    with pilot.database() as (admin, profiles, postgres):
        if profiles != data["profiles"] or postgres != data["postgres"]:
            raise ValueError("environment changed")
        for case in remaining:
            if meter.stop:
                break
            clock = pilot.DialogueClock()
            with patch("django.utils.timezone.now", new=clock), \
                 patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="pilot-only"), \
                 patch.object(pilot.openai_provider, "_post", new=meter.request):
                rows.append(pilot.dialogue(case, admin, meter, 1, clock=clock))
    inputs()
    suffix = pilot.summarize(rows, meter, remaining, 1)
    previous = data["rows"]["openai"]
    prior = [c for r in previous for t in r["turns"] for c in t["calls"]]
    meter.calls = prior + meter.calls
    meter.spent += sum(Decimal(c["usd"]) for c in prior if c["usd"] is not None)
    if args.finish:
        data["first_continuation"] = data.pop("continuation")
    data["continuation"] = dict(source=digest, script=pilot.file_hash(Path(__file__)),
                                time=datetime.now(timezone.utc).isoformat(), skipped_existing=len(previous),
                                budget_usd=str(meter.budget), max_calls=meter.max_calls, suffix=suffix,
                                initial_stop=data["summary"][0]["stopped"])
    previous.extend(rows)
    data["summary"][0] = pilot.summarize(previous, meter, cases, 1)
    with target.open("x", encoding="utf8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)
    print(target.name, len(rows), suffix["stopped"], suffix["total_usd"])


if __name__ == "__main__":
    main()

