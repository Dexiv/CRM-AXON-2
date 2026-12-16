"""Diagnostic only. Force a missed primary reading, invoke only the real two review paths."""
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import partial
from getpass import getpass, GetPassWarning
import json
import os
from pathlib import Path
import sys
from time import monotonic
from unittest.mock import patch
import warnings

from pilot25 import OUT, PANEL, ROOT, VERSIONS, require
import pilot25
from pilot24 import pilot
from axon.core import deadline, reasoning, model_transport, validation_trace
from axon.test_extraction24 import profile_packet
from axon.test_reasoning import change, update

BUDGET = {"openai":"0.012", "anthropic":"0.022"}
PATH = OUT / "probe25.json"
EMPTY = dict(intent="clarify", ask="", changes=[])


def plan():
    # Each tuple is current text, profile, intended patch, any delivered question.
    tests = [
        ("И ещё, балдар болбойт.", "hotel", {"children_ages":"none"}, "check_in"),
        ("Саламатсыздарбы, йогага жазылсак дейбиз.", "sport", {"service":"yoga"}, ""),
        ("Абонементтердин баасын билгим келет.", "sport", {"kind":"membership"}, ""),
        ("Без открытки, пожалуйста.", "florist", {"add_card":False}, "palette"),
        ("Без детей не поедем.", "hotel", {}, "check_in"),
        ("Балдардын жашын азырынча билбейм.", "hotel", {}, "check_in"),
        ("Not yoga, I haven't made up my mind.", "sport", {}, ""),
        ("I'm only comparing memberships, nothing decided.", "sport", {}, ""),
        ("Открытка под вопросом, я ещё решаю.", "florist", {}, "palette"),
        ("Балдар болбойт десек гана.", "hotel", {}, "check_in"),
    ]
    rows = []
    for i,(text, profile, expected, asked) in enumerate(tests):
        fields = dict(hotel=["check_in","check_out","adults","children_ages"],
                      sport=["service","kind","participants"], florist=["palette","bouquets","add_card"])
        facts = dict(hotel={"rooms":3,"category":"Twin"}, sport={}, florist={"occasion":"Свадьба"})
        if profile == "florist":
            config = json.loads((ROOT/"axon/examples/florist.json").read_bytes())
            context = dict(fields=config["profile"]["fields"], private=config["profile"]["private"],
                           asked=[asked], facts=facts[profile], missing=fields[profile])
            packet = reasoning.packet(text,context,config["assistant"],date(2026,12,16),{})
        else:
            packet = profile_packet(profile,text,facts[profile],asked,fields[profile])
        require(reasoning.omission_fields(packet), "ineligible diagnostic")
        rows.append(dict(id=i,profile=profile,packet=packet,expected=expected))
    return rows


def measure(test, meter):
    data, expected = test["packet"], test["expected"]
    if expected:
        key, value = next(iter(expected.items()))
        meter.script = update(change(key,str(value).lower(),data["text"]))
    else:
        meter.script = EMPTY
    before = len(meter.calls)
    meter.begin_dialogue()
    started = monotonic()
    inspect = model_transport.check_omission
    with patch.dict(os.environ, AXON_OPENAI_API_KEY="pilot-only", AXON_OPENAI_MODEL=meter.model), \
            patch.object(pilot.openai_provider, "_post", new=meter.request), deadline.turn(), \
            validation_trace.capture(data) as trace:
        result = reasoning.interpret(data,lambda _: EMPTY,
                 omission_readers=(inspect,partial(inspect,challenge=True)))
    matched = result.patch == expected and result.intent == ("update" if expected else "clarify")
    return dict(id=test["id"],passed=matched,intent=result.intent,fields=sorted(result.patch),
                checks=trace,calls=meter.calls[before:],ms=round(1000*(monotonic()-started)))


def main(live):
    tests = plan()
    require(pilot.code_hash() == VERSIONS["candidate"], "different code")
    require(sum(map(Decimal,BUDGET.values())) + 2*sum(map(Decimal,
            pilot25.BUDGET.values())) <= Decimal("0.25"), "pilot budget")
    if live:
        require(not PATH.exists() and sys.stdin.isatty(),"new diagnostic and secure input only")
        with warnings.catch_warnings():
            warnings.simplefilter("error",GetPassWarning)
            keys = {n:getpass(n+" API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "invalid keys")
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:pilot.Meter(n,k,live=live,max_calls=20,budget=Decimal(BUDGET[n])) for n,k in keys.items()}
    rows = {n:[] for n in PANEL}
    for i,test in enumerate(tests):
        for n in pilot.provider_order(meters,i,0,"trial20"):
            if not meters[n].stop:
                rows[n].append(measure(test,meters[n]))
    require(pilot.code_hash() == VERSIONS["candidate"] and tests == plan(), "changed diagnostic")
    if live:
        with PATH.open("x",encoding="utf8") as stream:
            json.dump(dict(code=pilot.code_hash(),plan=pilot.digest(tests),script=pilot.file_hash(Path(__file__)),
                time=datetime.now(timezone.utc).isoformat(), mode="forced_clarification",rows=rows,
                budget=BUDGET,stopped={n:m.stop for n,m in meters.items()}),stream,indent=2)
    for n,m in meters.items():
        failed = [r["id"] for r in rows[n] if not r["passed"]]
        print(n,len(rows[n]),len(m.calls),m.spent,m.stop,failed)
        require(live or len(rows[n]) == len(tests) and not failed,"rehearsal failed")


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--live"]), "usage: probe25.py [--live]")
    main(len(sys.argv)>1)
