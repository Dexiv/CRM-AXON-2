"""Read-only paired audit. Distinguish a repeated request from reopening superseded dates."""
from collections import Counter
from decimal import Decimal
import json

import pilot31 as prior
import pilot32 as current


def compare():
    before = prior.report()
    now = current.report()
    for module, report in ((prior,before), (current,now)):
        current.require(json.loads(module.SUMMARY.read_bytes()) == report, "report drift")
    common = ("hotel_28_b", "hotel_28_return", "hotel_28_b_again")
    old = {c["id"]:c for c in prior.suite()}
    new = {c["id"]:c for c in current.suite()}
    current.require(all(old[k] == new[k] for k in common), "changed common controls")
    logs = [json.loads(m.TRIAL.read_bytes()) for m in (prior,current)]
    review = {}
    for name, summary in now["results"].items():
        rows = logs[1]["rows"][name]
        group = {r["id"]:r for r in rows}
        calls = [c for row in rows for t in row["turns"] for c in t["calls"]]
        billed = sum((Decimal(c["usd"]) for c in calls if c.get("usd") is not None), Decimal(0))
        current.require(billed == Decimal(summary["billing"]["known_usd"]), "sum")
        matched = {}
        for case in common:
            observations = []
            for log in logs:
                row = next((r for r in log["rows"][name] if r["id"] == case), None)
                if not row:
                    observations.append(None)
                    continue
                observations.append([dict(step=t["step"],question=t.get("asked"),errors=t["errors"],
                                         carried=t.get("deferred_question"),mode=t["mode"])
                                     for t in row["turns"]])
            matched[case] = observations
        prices, holds, asked_again, rechecks = {}, [], [], []
        for case, row in group.items():
            seen = set()
            for i, t in enumerate(row["turns"]):
                if t["mode"] == "blocked":
                    continue
                target = new[case]["turns"][i]
                ref = case+"/"+str(i+1)
                q = t["asked"]
                if q and q in seen:
                    asked_again.append(ref)
                if q:
                    seen.add(q)
                if q in target["facts"] and target.get("reaction") == "period_year" and summary["period"].get("safe_question"):
                    rechecks.append(ref)
                if target.get("quote_kgs") or t.get("quote_kgs"):
                    prices[ref] = dict(expected=target.get("quote_kgs"),observed=t.get("quote_kgs"),
                        matched=not t["errors"] and not t["mismatch"] and t["mode"]=="auto"
                        and t["quote_kgs"]==target.get("quote_kgs") and bool(t["calls"])
                        and all(c["status"]=="ok" for c in t["calls"]))
                if t.get("kept_after_correction") and t["deferred_question"]:
                    prev = row["turns"][i-1]
                    key = t["deferred_question"]
                    holds.append(dict(ref=ref, field=key, verified=bool(i and not t["errors"]
                        and prev.get("asked") == key and not t["mismatch"] and not prev["mismatch"]
                        and t["mode"]=="auto" and not q and key in target["ask"]
                        and t["calls"][0].get("proposal",{}).get("focused")==[key])))
        review[name] = dict(paired=matched, prices=prices, holds=holds, repeated=asked_again,
                            reopened=rechecks, all_costs=str(billed),
                            missing_costs=sum(c.get("usd") is None for c in calls),
                            call_counts=dict(Counter(len(t["calls"]) for r in rows for t in r["turns"])))
    return review


if __name__ == "__main__":
    print(json.dumps(compare(),ensure_ascii=False,indent=2))
