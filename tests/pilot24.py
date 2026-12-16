"""Synthetic AXON 0.24. Live calls require an explicit option and a hidden terminal."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
from getpass import GetPassWarning, getpass
import json
from pathlib import Path
import warnings
import sys

import bank24
import pilot23
from pilot23 import ROOT, PANEL, measure, pilot, require

CODE = "44465a341b874720426086b6f22a946bdd494ccad51169b619e3d4092c0f00d3"
BUDGET = {"new": ("0.023", "0.042"), "repeat": ("0.023", "0.042"), "trial20": ("0.055", "0.095")}
BANK = "07e491463665d0810479081fd095c384f629c01b43012f5d8a0f13293ddb0244"
FRESH = "581baf1bdd9f68a70fb1e781432da7014c00ee0cb153e1578c3b874de9ff99ae"
SCRIPTED = "eeb0075030b91b097ac2a104c9c1739b669f696c9679fb6c4bbcd20dd82fad38"
OUT = ROOT / "outputs/pilot"


def plan(group, offline=False):
    require(pilot.PANELS["core"] == PANEL, "changed panel")
    if group == "new":
        cases = bank24.scripted() if offline else bank24.cases()
        require(pilot.file_hash(Path(bank24.__file__)) == BANK
                and pilot.digest(cases) == (SCRIPTED if offline else FRESH), "changed bank")
    else:
        cases, _ = pilot23.plan("new" if group == "repeat" else group, offline)
    for case in cases:
        for t in case["turns"]:
            require(("script" in t) == offline, "invalid reference")
            pilot.openai_provider._public_text(t["text"])
    return cases, dict(code=CODE, group=group, cases=pilot.digest(cases),
                       script=pilot.file_hash(Path(__file__)), runner=pilot.file_hash(Path(pilot23.__file__)),
                       mode="offline" if offline else "live", clock=pilot.START.isoformat(),
                       budget=dict(zip(PANEL, BUDGET[group])), allowance=6 if group == "trial20" else 3,
                       max_calls=3 * sum(len(c["turns"]) for c in cases),
                       models={n: pilot.RATES[n][0] for n in PANEL})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=BUDGET)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    cases, meta = plan(args.group, not args.live)
    out = OUT / f"trial24-{args.group}.json"
    require(pilot.code_hash() == CODE, "changed code")
    if args.live:
        require(sys.stdin.isatty() and not out.exists(), "secure terminal and new run required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            keys = {n: getpass(n + " API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "invalid credentials")
    else:
        keys = dict.fromkeys(PANEL, "offline")
    meters = {n: pilot.Meter(n, k, live=args.live, max_calls=meta["max_calls"],
                             budget=Decimal(meta["budget"][n])) for n,k in keys.items()}
    for m in meters.values():
        m.timeout_allowance = meta["allowance"]
    rows = {n: [] for n in PANEL}
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "profiles changed")
        for i, case in enumerate(cases):
            for n in pilot.provider_order(meters, i, 0, "trial20"):
                if not meters[n].stop:
                    rows[n].append(measure(case, admin, meters[n]))
                    require(meters[n].stop != "side_effect", "unexpected operation")
    require(pilot.code_hash() == CODE and meta == plan(args.group, not args.live)[1], "code changed")
    if args.live:
        result = dict(meta, profiles=profiles, postgres=postgres, rows=rows,
                      time=datetime.now(timezone.utc).isoformat(), stopped={n:m.stop for n,m in meters.items()})
        with out.open("x", encoding="utf8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
    for n,m in meters.items():
        failed = [r["id"] for r in rows[n] if not r["passed"]]
        print(n, len(rows[n]), len(m.calls), m.stop, m.spent, failed)
        if not args.live:
            require(len(rows[n]) == len(cases) and not failed, "rehearsal failed")


if __name__ == "__main__":
    main()