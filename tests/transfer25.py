"""Complete the untouched suffix only. Keep the original timeout in the first run."""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import getpass, GetPassWarning
import json
from pathlib import Path
import sys
import warnings

import challenge25 as challenge
from probe25 import OUT, pilot, measure, require

PARENT = "8ad5fd1e3c02450a44fe30d517a2cd34c52245ceaadce022eb8757c41d3ca2a4"
BUDGET = {"openai":"0.006"}
PATH = OUT/"transfer25.json"


def plan():
    from report25 import load
    prior, fingerprint = load(challenge.PATH, PARENT)
    tests = challenge.plan()
    rows = prior["rows"]["openai"]
    require(fingerprint == PARENT and prior["plan"] == pilot.digest(tests)
            and prior["stopped"]["openai"] == "provider_error"
            and rows[-1]["calls"][-1]["failure_code"] == "timeout"
            and [r["id"] for r in rows] == list(range(10)), "different interruption")
    return tests[len(rows):]


def check_budget():
    import report25 as audit
    groups = [audit.arm(n)[2] for n in audit.VERSIONS] + [audit.probe()[1],audit.probe(challenge)[1]]
    prior = sum(Decimal(s["billing"]["known_usd"])+Decimal(s["billing"]["reserve_usd"])
                for group in groups for s in group.values())
    require(prior + sum(map(Decimal,audit.pilot25.BUDGET.values())) + Decimal(BUDGET["openai"]) <= audit.LIMIT,
            "insufficient remaining budget")


def main(live):
    tests = plan()
    require(pilot.code_hash() == challenge.FINAL and len(tests)==4, "wrong sources")
    if live:
        check_budget()
        require(not PATH.exists() and sys.stdin.isatty(), "new continuation and secure input only")
        with warnings.catch_warnings():
            warnings.simplefilter("error",GetPassWarning)
            key = getpass("openai API key: ")
        require(bool(key), "missing key")
    else:
        key = "offline"
    m = pilot.Meter("openai",key,live=live,max_calls=8,budget=Decimal(BUDGET["openai"]))
    results = []
    for test in tests:
        if not m.stop:
            results.append(measure(test,m))
    require(pilot.code_hash() == challenge.FINAL and tests == plan(), "changed sources")
    if live:
        with PATH.open("x",encoding="utf8") as stream:
            json.dump(dict(code=challenge.FINAL,parent=PARENT,plan=pilot.digest(tests),mode="forced_clarification",
                script=pilot.file_hash(Path(__file__)),runner=pilot.file_hash(Path(challenge.probe25.__file__)),
                time=datetime.now(timezone.utc).isoformat(),rows={"openai":results},
                budget=BUDGET,stopped={"openai":m.stop}),stream,indent=2)
    print(len(results),len(m.calls),m.spent,m.stop,[r["id"] for r in results if not r["passed"]])
    require(live or len(results)==4 and all(r["passed"] for r in results), "invalid simulation")


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--live"]), "usage: transfer25.py [--live]")
    main(len(sys.argv)>1)
