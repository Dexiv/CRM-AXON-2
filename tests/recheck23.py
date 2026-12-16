"""Post-development rerun on the same eight cases. Never replace the first attempts."""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import GetPassWarning, getpass
import json
from pathlib import Path
import sys
import warnings

from pilot23 import PANEL, ROOT, measure, pilot, plan, require

FINAL = "3e85402b06055b32d64e8a32b6f2f7f72c4da0df21dfaf7b32b02e098dd8f790"
LIMITS = {"openai": "0.019", "anthropic": "0.033"}
OUT = ROOT / "outputs/pilot/trial23-final.json"


def settings():
    cases, initial = plan("new")
    return cases, dict(initial, code=FINAL, group="final", budget_per_provider=LIMITS,
                       recheck=pilot.file_hash(Path(__file__)))


def main():
    live = sys.argv[1:] == ["--live"]
    require(live or len(sys.argv) == 1, "unexpected arguments")
    require(pilot.code_hash() == FINAL, "wrong release")
    cases, meta = settings()
    if live:
        require(sys.stdin.isatty() and not OUT.exists(), "secure terminal and first rerun required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            keys = {n: getpass(n + " API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "invalid credentials")
    else:
        keys = dict.fromkeys(PANEL, "offline")
        cases, _ = plan("new", offline=True)
    meters = {n: pilot.Meter(n, k, live=live, max_calls=meta["max_calls"], budget=Decimal(LIMITS[n]))
              for n,k in keys.items()}
    for m in meters.values():
        m.timeout_allowance = meta["timeout_allowance"]
    rows = {n: [] for n in PANEL}
    with pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "profiles changed")
        for i, case in enumerate(cases):
            for n in pilot.provider_order(meters, i, 0, "trial20"):
                if not meters[n].stop:
                    rows[n].append(measure(case, admin, meters[n]))
                    require(meters[n].stop != "side_effect", "unexpected operation")
    require(pilot.code_hash() == FINAL and meta == settings()[1], "code changed")
    if live:
        result = dict(meta, mode="live", profiles=profiles, postgres=postgres,
                      time=datetime.now(timezone.utc).isoformat(), rows=rows,
                      stopped={n: m.stop for n, m in meters.items()})
        with OUT.open("x", encoding="utf8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
    for n, m in meters.items():
        failed = [r["id"] for r in rows[n] if not r["passed"]]
        print(n, len(rows[n]), len(m.calls), m.stop, m.spent, failed)
        if not live:
            require(len(rows[n]) == len(cases) and not failed, "rehearsal failed")


if __name__ == "__main__":
    main()