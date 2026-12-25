"""Recompute the paired control results independently of the running server."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from unittest.mock import patch

import audit38
from audit38 import LOG, check, digest

CONTROL = "ed91a959241ac890785c30bc0d5ff304a93d7e95226b2f7d0a1e7d9c773e8856"


def load(file):
    return json.loads((LOG / (file+".json")).read_bytes())


def bank():
    return [case for case in audit38.fixtures() if case["id"] != "hotel_36_question"]


def check_plan(plan, cases):
    old = load("plan38")
    check(all(plan[k] == old[k] for k in (
        "profiles","cases","guides","clock","models","rates_per_million","budget_usd","pass_rule",
        "journeys")), "protocol drift")
    check(digest(cases) == plan["bank"] == plan["controls"] == CONTROL, "paired bank")
    check(plan["cases_per_model"] == len(cases) == 35 and
          plan["turns_per_model"] == sum(len(c["turns"]) for c in cases) == 50 and
          plan["max_calls_per_model"] == 150 and
          Counter(c["group"] for c in cases) == plan["groups"], "coverage")


def run():
    audit38.run()
    report = load("report39")
    for key in ("plan", "trial"):
        data = (LOG / f"{key}39.json").read_bytes().replace(b"\r\n",b"\n")
        check(sha256(data).hexdigest() == report[key],"control file hash")
    trial = load("trial39")
    with patch.object(audit38,"check_plan",check_plan):
        results = audit38.audit(load("plan39"),trial,report,bank())
    for name,result in results.items():
        old = {r["id"]:r for r in load("trial38")["rows"][name] if r["id"]!="hotel_36_question"}
        new = {r["id"]:r for r in trial["rows"][name]}
        check(old.keys() == new.keys(), "case pairing")
        result["previous_passed"] = sum(r["passed"] for r in old.values())
        result["previous_usd"] = str(sum(Decimal(c["usd"]) for r in old.values()
                                          for t in r["turns"] for c in t["calls"]))
        result["regressions"] = sorted(k for k in old if old[k]["passed"] and not new[k]["passed"])
        result["recoveries"] = sorted(k for k in old if new[k]["passed"] and not old[k]["passed"])
    return results


if __name__ == "__main__":
    print(json.dumps(run(),indent=2))

