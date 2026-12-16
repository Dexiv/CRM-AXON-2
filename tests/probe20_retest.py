"""Two explicit mechanism probes. Report separately from the diagnostic trial."""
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
from tools.pilot_meter import price
from axon.core.openai_provider import _public_text

OUT = ROOT / "outputs/pilot/probe20-retest.json"
CODE = "5251ae95b2b0c91e425e4cbe85c94f7ea817eb2d34fb2328bd3d2b6571096138"


def step(text, facts, stage, field="", **values):
    _public_text(text)
    return dict(text=text, facts=facts, stage=stage, mode="auto", ask=[field] if field else [],
                reaction=None, **values)


def probes():
    a = dict(item="Худи", size="M", color="Синий")
    b = dict(a, fulfillment="Самовывоз")
    c = dict(kind="membership")
    d = dict(c, participants=2)
    return [dict(id="apparel_20_probe", profile="apparel", turns=[
        step("Худи M Синий", a, "selection", "quantity"),
        step("Самовывоз", b, "selection", "quantity"),
        step("2", dict(b, quantity=2), "review")]),
        dict(id="sport_20_probe", profile="sport", turns=[
        step("Абонемент", c, "intake", "service"),
        step("2 человека", d, "intake", "service"),
        step("Йога", dict(d, service="yoga"), "offered", quote_kgs="6000.00",
             offer_check=pilot.pilot_expectations.OFFERS["sport_membership_replaces_slot"])])]


def outcomes(rows):
    expected = probes()
    for name in pilot.PANELS["core"]:
        for case, row in zip(expected, rows[name]):
            if case["id"] != row["id"]:
                raise ValueError("probe order")
            for t in row["turns"]:
                for call in t["calls"]:
                    cost = price(name, call) if call["resolved_model"] == pilot.RATES[name][0] else None
                    if (str(cost) if cost is not None else None) != call["usd"]:
                        raise ValueError("billing mismatch")
    return {name: {row["id"]: bool(row["passed"] and len(row["turns"]) == 3
            and row["turns"][0]["asked"] and row["turns"][1].get("deferred_question") == row["turns"][0]["asked"]
            and not row["turns"][1]["asked"] and not any(t["errors"] for t in row["turns"]))
            for row in group} for name, group in rows.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    cases = probes()
    if not args.live:
        if OUT.exists():
            result = json.loads(OUT.read_bytes())
            if (result["code"] != CODE or result["script"] != pilot.file_hash(Path(__file__))
                    or result["outcomes"] != outcomes(result["rows"])):
                raise ValueError("invalid probe")
            print(result["outcomes"])
        else:
            print("2 cases, 6 turns, no API calls")
        return
    if OUT.exists() or pilot.code_hash() != CODE or not sys.stdin.isatty():
        parser.error("requires original code, no prior report and secure input")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        keys = {name: getpass(name + " API key: ") for name in pilot.PANELS["core"]}
    if not all(keys.values()) or len(set(keys.values())) != 2:
        parser.error("invalid credentials")
    meters = {k: pilot.Meter(k, v, live=True, max_calls=18, budget=Decimal("0.018")) for k,v in keys.items()}
    rows = {n: [] for n in meters}
    with pilot.database() as (admin, profiles, postgres):
        if profiles != pilot.APPROVED_PROFILES:
            raise ValueError("unknown profiles")
        for index, case in enumerate(cases):
            for name in pilot.provider_order(meters, index, 0, "trial20"):
                meter = meters[name]
                if meter.stop:
                    continue
                clock = pilot.DialogueClock()
                with patch("django.utils.timezone.now", new=clock), \
                     patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="pilot-only"), \
                     patch.object(pilot.openai_provider, "_post", new=meter.request):
                    rows[name].append(pilot.dialogue(case, admin, meter, 1, clock=clock))
    summary = [pilot.summarize(rows[n], m, cases, 1) for n,m in meters.items()]
    result = dict(code=CODE, mode="live", rates=pilot.RATES, profiles=profiles, postgres=postgres,
                  time=datetime.now(timezone.utc).isoformat(), script=pilot.file_hash(Path(__file__)),
                  rows=rows, summary=summary, outcomes=outcomes(rows))
    with OUT.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(result["outcomes"])


if __name__ == "__main__":
    main()
