"""Paired, synthetic AXON 0.28. Offline unless --live and a matching frozen plan."""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import getpass, GetPassWarning
import json
import os
from pathlib import Path
from unittest.mock import patch
import sys
import warnings

from pilot26 import ROOT, OUT, PANEL, PROFILES, GUIDE_HASH, GUIDES, require, publish, measure, pilot

FOLDER = ROOT / "tests"
BANKS = ("hotel28.json", "portable28.json", "controls28.json")
BASE = "de8b30ee32ef90eaa43883c8f065efee05b14bed8c37828f0bd415951cfdaaea"
LIMITS = {"first": ("0.055", "0.085"), "repeat": ("0.045", "0.065")}
MODELS = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5-5"}


def cases(offline=False):
    hotel, other, controls = (json.loads((FOLDER / f).read_bytes()) for f in BANKS)
    result = [v for pair in zip(hotel, other, strict=True) for v in pair]
    result[0:0] = controls
    require(len(result) == len({x["id"] for x in result}) == 14, "case count")
    for c in result:
        for t in c["turns"]:
            if t.get("quote_kgs"):
                t["offer_check"] = tuple(t["offer_check"])
            if t.get("consult"):
                t.setdefault("locale", "ru" if c["language"] == "mixed" else c["language"])
                require(t["locale"] in ("ru", "ky", "en"), "guide locale")
            pilot.openai_provider._public_text(t["text"])
            if not offline:
                del t["script"]
    return result


def plan(arm):
    trial = cases()
    code = pilot.code_hash()
    require(arm != "first" or code == BASE, "initial release changed")
    require(pilot.file_hash(GUIDES) == GUIDE_HASH and
            {n: pilot.RATES[n][0] for n in PANEL} == MODELS, "model or source mismatch")
    scripts = (*BANKS, "pilot23.py", "pilot26.py", "pilot28.py", "metrics28.py")
    return dict(arm=arm, code=code, cases=pilot.digest(trial), clock=pilot.START.isoformat(),
                scripts={f: pilot.file_hash(FOLDER/f) for f in scripts}, profiles=PROFILES,
                guides=GUIDE_HASH, models=MODELS, rates={n:list(pilot.RATES[n]) for n in PANEL},
                budget=dict(zip(PANEL, LIMITS[arm])), allowance=3,
                max_calls=3*sum(len(c["turns"]) for c in trial))


def write_new(path, data):
    with path.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


class Observed(pilot.Meter):
    """Only diagnostic categories, public field IDs and evidence offsets. Never free text."""
    def request(self, body, placeholder):
        result = super().request(body, placeholder)
        if self.live:
            packet = json.loads(json.loads(body)["input"])
            ids = {f["id"] for f in packet["fields"]}
            try:
                proposal = pilot.openai_provider._answer(result, ("intent", "changes", "ask"))
                changes = proposal["changes"]
                spans = []
                for c in changes[:12]:
                    field, quote = c["field"], c["evidence"]
                    if field in ids and isinstance(quote, str):
                        start = packet["text"].find(quote)
                        spans.append([field, start, len(quote)])
                intent = proposal["intent"]
                self.calls[-1]["proposal"] = dict(
                    intent=intent if intent in ("consult","handoff","update","clarify","pause",
                                                "acknowledge","scope_review") else "other",
                    spans=spans, focused=[k for k in packet.get("asked", []) if k in ids])
            except (ValueError, TypeError, KeyError, IndexError):
                pass
        return result


def credentials():
    require(sys.stdin.isatty(), "hidden terminal required")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        keys = {n: getpass(n+" API key: ") for n in PANEL}
    require(all(keys.values()) and len(set(keys.values())) == 2, "missing provider credentials")
    return keys


def run(arm, live, freeze=False):
    OUT.mkdir(exist_ok=True)
    target = OUT/f"trial28-{arm}.json"
    lock = OUT/f"plan28-{arm}.json"
    bank = cases(offline=not live)
    if live or freeze:
        meta = plan(arm)
        if arm == "repeat":
            previous = json.loads((OUT/"plan28-first.json").read_bytes())
            require(all(previous[k] == meta[k] for k in ("cases","profiles","guides","models","rates","scripts")),
                    "criteria or inputs changed")
    else:
        meta = dict(budget=dict(zip(PANEL, LIMITS[arm])), allowance=3, max_calls=174)
    if live:
        require(not target.exists() and json.loads(lock.read_bytes()) == meta, "unfrozen or used trial")
        keys = credentials()
        # Reserve the run name before the first possible paid request, including on interruption.
        write_new(target, dict(meta, state="started"))
    else:
        keys = dict.fromkeys(PANEL, "offline")
    meters = {n: Observed(n,key,live=live,max_calls=meta["max_calls"],budget=Decimal(meta["budget"][n]))
              for n,key in keys.items()}
    for meter in meters.values():
        meter.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}
    # An explicitly discussed optional choice must be settled before a quote.
    questions = {"category": "Что указать в поле «Категория»? Варианты — Twin, Double, Family."}
    with patch.dict(pilot.pilot_expectations.QUESTIONS, questions), pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES and publish(admin) == PROFILES, "changed profile")
        for i, case in enumerate(bank):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                m = meters[n]
                if m.stop:
                    continue
                row = measure(case,admin,m)
                rows[n].append(row)
                print(n, row["id"], row["passed"], len(row["turns"]), len(m.calls), m.spent, m.stop, flush=True)
                if not live and not row["passed"]:
                    print([(t["step"],t["errors"],t.get("mismatch"),t.get("asked"),t.get("checks"))
                           for t in row["turns"] if t["errors"]])
                if live:
                    snapshot = dict(meta, mode="live", state="partial", rows=rows, postgres=postgres,
                        stopped={k:x.stop for k,x in meters.items()},
                        time=datetime.now(timezone.utc).isoformat())
                    tmp = target.with_suffix(".tmp")
                    write_new(tmp, snapshot)
                    os.replace(tmp, target)
                require(m.stop != "side_effect", "unexpected side effect")
    if live or freeze:
        require(plan(arm) == meta, "inputs changed")
    if live:
        snapshot["state"] = "stopped" if any(snapshot["stopped"].values()) else "complete"
        write_new(tmp, snapshot)
        os.replace(tmp, target)
    else:
        require(all(len(rs) == len(bank) and all(r["passed"] for r in rs) for rs in rows.values()), "offline failure")
        if freeze:
            write_new(lock,meta)
            print("Frozen", pilot.digest(meta))


if __name__ == "__main__":
    require(sys.argv[1:2] and sys.argv[1] in LIMITS and sys.argv[2:] in ([],["--live"],["--freeze"]),
            "pilot28.py first|repeat [--freeze|--live]")
    run(sys.argv[1], "--live" in sys.argv, "--freeze" in sys.argv)
