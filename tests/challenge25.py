"""After-review diagnostic. All existing packets plus four separate transfer controls."""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import getpass, GetPassWarning
import json
from pathlib import Path
import sys
import warnings
from copy import deepcopy

import probe25
from probe25 import OUT, PANEL, require, pilot, measure

FINAL = "31e5fc29223ffc785e51142e917035b7291eca54fe8aef46381dbe5d59ce8be8"
BUDGET = {"openai":"0.009","anthropic":"0.017"}
PATH = OUT / "challenge25.json"


def plan():
    tests = probe25.plan()
    for source,text,expected in (
        (1,"I'd like to know the price for swimming.",{"service":"swimming"}),
        (3,"Хотелось бы добавить открытку.",{"add_card":True}),
        (1,"Cancel my swimming registration now.",{}),
        (2,"Мне нужен человек для продления абонемента.",{})):
        extra = deepcopy(tests[source])
        extra.update(id=len(tests),expected=expected)
        extra["packet"]["text"] = text
        require(probe25.reasoning.omission_fields(extra["packet"]), "ineligible transfer")
        tests.append(extra)
    return tests


def budget_check():
    from report25 import probe
    original = probe()[1]
    amounts = [v["billing"] for v in original.values()]
    spent = sum(Decimal(v["known_usd"])+Decimal(v["reserve_usd"]) for v in amounts)
    require(spent+sum(map(Decimal,BUDGET.values()))+2*sum(map(Decimal,probe25.pilot25.BUDGET.values()))
            <= Decimal("0.25"),"insufficient budget")


def main(live):
    require(pilot.code_hash() == FINAL, "different release")
    tests = plan()
    if live:
        budget_check()
        require(not PATH.exists() and sys.stdin.isatty(), "new diagnostic and secure input only")
        with warnings.catch_warnings():
            warnings.simplefilter("error",GetPassWarning)
            keys = {n:getpass(n+" API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "invalid keys")
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:pilot.Meter(n,k,live=live,max_calls=28,budget=Decimal(BUDGET[n])) for n,k in keys.items()}
    rows = {n:[] for n in PANEL}
    for i,test in enumerate(tests):
        for n in pilot.provider_order(meters,i,1,"trial20"):
            if not meters[n].stop:
                rows[n].append(measure(test,meters[n]))
    require(pilot.code_hash() == FINAL and tests == plan(), "changed diagnostic")
    if live:
        with PATH.open("x",encoding="utf8") as stream:
            json.dump(dict(code=FINAL,plan=pilot.digest(tests),script=pilot.file_hash(Path(__file__)),
                runner=pilot.file_hash(Path(probe25.__file__)),time=datetime.now(timezone.utc).isoformat(),
                mode="forced_clarification",rows=rows,budget=BUDGET,stopped={n:m.stop for n,m in meters.items()}),
                stream,indent=2)
    for n,m in meters.items():
        failed = [r["id"] for r in rows[n] if not r["passed"]]
        print(n,len(rows[n]),len(m.calls),m.spent,m.stop,failed)
        require(live or len(rows[n]) == len(tests) and not failed,"rehearsal failed")


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--live"]), "usage: challenge25.py [--live]")
    main(len(sys.argv)>1)
