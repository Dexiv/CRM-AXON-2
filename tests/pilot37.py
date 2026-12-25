"""AXON 0.37. Same paired protocol and meters as 0.36, new isolated artifacts."""
from collections import Counter
from datetime import date
import json
import sys
from unittest.mock import patch

import pilot36 as base
from pilot36 import (FOLDER, GUIDE_HASH, GUIDES, OUT, pilot, require, manifest,
                     suite as controls, turn as original_turn, summary as original_summary)

LOCK, OFFLINE, TRIAL, REPORT = [OUT / (s+"37.json") for s in ("plan","offline","trial","report")]
BASELINE = "1a3c26d99115afe8e93d31cdd2576d546d6739869c253328c13f468e1ea77e94"


def suite():
    old = controls()
    require(pilot.digest(old) == BASELINE, "control drift")
    fresh = json.loads((FOLDER/"fresh37.json").read_bytes())
    bank = [dict(s,group="new") for s in fresh] + old
    require(len(bank) == len({s["id"] for s in bank}) == 28, "case identities")
    for case in fresh:
        require(case["profile"] in base.SECOND and 1 <= case["count"] <= 2
                and 1 <= len(case["turns"]) <= 2, "fixture")
        for spec in case["turns"]:
            pilot.openai_provider._public_text(spec["text"])
            require(spec["intent"] in base.INTENTS and bool(spec["fields"]) == (spec["intent"]=="change")
                    and (spec["target"] is not None) == (spec["intent"] in ("change","cancel"))
                    and (not spec["target"] or 1 <= spec["target"] <= case["count"]), "target")
    return bank


def plan():
    meta = manifest()
    require(pilot.file_hash(GUIDES) == GUIDE_HASH, "guide drift")
    meta["scripts"].update({p.name:pilot.file_hash(p) for p in FOLDER.glob("*.py")
                            if p.stem.startswith(("pilot","bank","metrics"))})
    bank = suite()
    count = sum(len(s["turns"]) for s in bank)
    require(count == 39, "bank turns")
    return json.loads(json.dumps(dict(meta, guides=GUIDE_HASH, bank=pilot.digest(bank),
                controls=BASELINE, cases_per_model=len(bank), turns_per_model=count,
                max_calls_per_model=3*count, groups=dict(Counter(s["group"] for s in bank)),
                pass_rule="all turns, exact intent/reason/mode/target/action/fields, no side effects")))


def rehearsal(spec):
    """Exercise the new protocol locally. Expected outputs are never sent to a live model."""
    if spec["profile"] != "hotel" or not spec["fields"]:
        return spec
    absolute = next(s for s in controls() if s["id"] == "hotel_35_checkout")
    if spec == dict(absolute["turns"][0],profile=absolute["profile"]):
        return spec
    initial = base.public_cases("hotel",2)[spec["target"]-1]["facts"]
    moves = {k:(date.fromisoformat(v)-date.fromisoformat(initial[k])).days
             for k,v in spec["fields"].items()}
    if len(moves) == 2 and len(set(moves.values())) == 1:
        moves = {":period":next(iter(moves.values()))}
    return dict(spec, fields={k:f"{v:+d}D" for k,v in moves.items()})


def turn(spec, meter, chat, previous, old):
    # Only observe the existing audit record. Do not modify CRM decisions or API calls.
    checks = []

    def observe(event):
        from django.db import transaction
        from axon.channels.http import scope
        from axon.models import Audit
        with transaction.atomic():
            tenant = scope("nomad-lab")
            payload = Audit.objects.get(tenant=tenant,topic="intent.read",payload__event=event).payload
            checks.extend(payload["checks"])
            return payload["reason"]

    if not meter.live:
        script = rehearsal(spec)
        # The protocol compares the canonical result against the ISO oracle.
        # Supply offsets only at the mock transport boundary.
        request = meter.request

        def scripted(body, placeholder):
            meter.script["changes"] = [dict(field=k,value=str(v),evidence=previous or spec["text"])
                                       for k,v in script["fields"].items()]
            result = request(body,placeholder)
            # The legacy offline verifier filters out synthetic interval keys.
            if ":period" in script["fields"]:
                return base.envelope(meter.script,{})
            return result

    with patch.object(base,"audit",observe):
        if meter.live:
            proposal, row = original_turn(spec,meter,chat,previous,old)
        else:
            with patch.object(meter,"request",scripted):
                proposal, row = original_turn(spec,meter,chat,previous,old)
    return proposal, dict(row,checks=checks)


def summary(name, rows, live):
    result = original_summary(name,rows,live)
    result["diagnostics"] = dict(Counter(c["code"] for r in rows for t in r["turns"]
                                         for c in t["checks"]))
    return result


def run(mode):
    # Reuse the exact 0.36 transaction, budget, replay and privacy gates. Isolate
    # this invocation so historical artifacts and controls remain read-only.
    with patch.multiple(base, LOCK=LOCK, OFFLINE=OFFLINE, TRIAL=TRIAL, REPORT=REPORT,
                        plan=plan, suite=suite, turn=turn, summary=summary):
        if mode == "--report":
            trial = json.loads(TRIAL.read_bytes())
            meta = json.loads(LOCK.read_bytes())
            require(meta == plan() and all(trial[k]==v for k,v in meta.items()), "input drift")
            require(json.loads(REPORT.read_bytes()) == base.report(trial), "report mismatch")
            print("Report verified")
        else:
            base.run(mode)


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"],["--report"]), "unexpected options")
    run(sys.argv[1] if sys.argv[1:] else "")
