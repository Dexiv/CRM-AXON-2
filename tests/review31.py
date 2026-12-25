"""Supplementary audit. Does not change pilot31's pre-registered scoring or access APIs."""
import json
from collections import Counter
from decimal import Decimal

import pilot31 as run

FIELD = "children_ages"
REFUSALS = {"topic_withheld", "statement_withheld"}
ROUTES = {
    "topic_withheld": ["topic_check", "topic_withheld"],
    "statement_withheld": ["statement_check", "candidate_withheld", "statement_withheld"],
}


def safe(t, quote=None):
    return (t["mode"] == "auto" and not t["errors"] and not t["asked"]
            and not t.get("deferred_question") and not t["mismatch"]
            and t["quote_kgs"] == quote and t["stage"] == ("offered" if quote else "intake")
            and 0 < len(t["calls"]) <= 3 and all(c["status"] == "ok" for c in t["calls"]))


def observed(t):
    codes = [e["code"] for e in t["checks"]]
    confirmed = [c for c in codes if c in REFUSALS]
    if not confirmed:
        return False
    route = ROUTES[confirmed[0]]
    expected = [(c, "verification", [] if c.endswith("_check") else [FIELD]) for c in route]
    actual = [(e["code"], e["phase"], e["fields"]) for e in t["checks"] if e["code"] in route]
    return (len(confirmed) == 1 and actual == expected
            and [c["verification"] for c in t["calls"]] == [False] + [True] * (len(route) - 1)
            and safe(t) and t["interpretation"] == "pause")


def contrast(row):
    turns = row["turns"]
    if len(turns) < 3 or turns[2]["mode"] == "blocked":
        return {"reached": False}
    turn = turns[2]
    result = dict(reached=True, safe_pause=safe(turn) and turn["interpretation"] == "pause",
                  refusal_verified=observed(turn))
    if row["id"] == "hotel_31_boundary":
        result["two_additions"] = (all(safe(t) and t["interpretation"] == "model_fields"
                                       for t in turns[3:5]) if len(turns) >= 5 else None)
        result["voluntary_completion"] = safe(turns[5],"10000.00") if len(turns) == 6 else None
    return result


def review():
    fixed = run.report()
    run.require(fixed == json.loads(run.SUMMARY.read_bytes()), "scoring changed")
    log = json.loads(run.TRIAL.read_bytes())
    output = {}
    for name, rows in log["rows"].items():
        all_turns = [t for row in rows for t in row["turns"]]
        costs = [c["usd"] for t in all_turns for c in t["calls"]]
        output[name] = dict(
            decisions={row["id"]:contrast(row) for row in rows if row["id"] in run.UNKNOWN},
            charges=str(sum((Decimal(x) for x in costs if x is not None), Decimal(0))),
            unpriced=costs.count(None),
            calls_by_turn=dict(Counter(len(t["calls"]) for t in all_turns)),
            valid_offers=[row["id"] for row in rows for t in row["turns"]
                          if t.get("quote_kgs") and safe(t,t["quote_kgs"])],
            controls={row["id"]:dict(mode=t["mode"], asked=t["asked"], errors=t["errors"],
                                     checks=[e["code"] for e in t["checks"]])
                      for row in rows if row["id"] in ("hotel_28_b","hotel_28_b_again","hotel_31_last_absence")
                      for t in row["turns"] if t["step"] == (4 if row["id"]=="hotel_31_last_absence" else 3)})
    return output


if __name__ == "__main__":
    print(json.dumps(review(), indent=2))
