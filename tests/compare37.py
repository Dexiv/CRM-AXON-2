"""Matched IDs only for before/after comparisons. No provider or Django imports."""
from decimal import Decimal
import json

import audit36
import audit37
from audit37 import LOG, check


def charges(rows):
    return sum((Decimal(c["usd"]) for r in rows for t in r["turns"] for c in t["calls"]),Decimal(0))


def relative_cases(bank):
    # The bank contains one absolute date request and nine relative ones.
    # This is a post-hoc diagnostic. Keep it separate from the frozen pass rule.
    cases = {case["id"] for case in bank if case["profile"] == "hotel" and
             any(t["intent"] == "change" for t in case["turns"])}
    cases.remove("hotel_35_checkout")
    check(len(cases)==9, "relative set")
    return cases


def computed(row):
    # A correct ISO proposal alone is insufficient evidence that the server
    # computed it. Require both independent readings to document a shift.
    if not row["passed"]:
        return False
    trace = row["turns"][-1]["checks"]
    phases = {event["phase"] for event in trace if event["code"] in {"period_shift","date_shift"}}
    return phases == {"primary","verification"} and not any(
        event["code"] in {"invalid_format","date_absolute"} for event in trace)


def compare():
    audit36.run()
    audit37.run()
    prev, current = [json.loads((LOG / f"trial{v}.json").read_bytes()) for v in ("36","37")]
    check(prev["models"] == current["models"] and prev["profiles"] == current["profiles"]
          and prev["rates_per_million"] == current["rates_per_million"]
          and prev["bank"] == current["controls"] and prev["clock"]==current["clock"], "paired inputs")
    relative = relative_cases(audit37.fixtures())
    results = {}
    for name in current["models"]:
        old = {r["id"]:r for r in prev["rows"][name]}
        rows = {r["id"]:r for r in current["rows"][name]}
        paired = {k:v for k,v in rows.items() if v["group"]!="new"}
        fresh = [r for r in rows.values() if r["group"]=="new"]
        check(old.keys() == paired.keys() and len(fresh)==8, "paired cases")
        prior_fail = {k for k,r in old.items() if not r["passed"]}
        new_fail = {k for k,r in paired.items() if not r["passed"]}
        results[name] = dict(
            paired=len(paired), old_passed=len(old)-len(prior_fail), now_passed=len(paired)-len(new_fail),
            improved=sorted(prior_fail-new_fail), regressed=sorted(new_fail-prior_fail),
            still_failing=sorted(prior_fail & new_fail), old_usd=str(charges(old.values())),
            now_paired_usd=str(charges(paired.values())), new_usd=str(charges(fresh)),
            new_passed=sum(r["passed"] for r in fresh), relative=len(relative),
            relative_passed=sum(rows[k]["passed"] for k in relative),
            double_shift_without_absolute=sum(computed(rows[k]) for k in relative),
            unconfirmed_shift_path=sorted(k for k in relative if not computed(rows[k])))
    return dict(previous=prev["code"],current=current["code"],results=results)


if __name__ == "__main__":
    print(json.dumps(compare(),indent=2))
