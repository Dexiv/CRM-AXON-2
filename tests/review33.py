"""Validate the offline lifecycle and separately rescore the earlier 0.32 live controls."""
import json

import pilot33 as p


def check(record, meta, bank):
    p.require(record["mode"] == "offline" and record["external_calls"] == 0
              and record["code"] == meta["code"] and record["source"] == p.frozen(meta["code"])
              and record["plan"] == p.pilot.file_hash(p.LOCK), "incorrect run or artifact")
    expected = []
    for case in bank:
        offers = sum(bool(t.get("quote_kgs")) for t in case["turns"])
        p.require(offers >= 1 and case["turns"][-1].get("quote_kgs"), "no final quote")
        expected.append(dict(id=case["id"], turns=len(case["turns"]), stale_rejected=offers - 1,
                             duplicate=True, states=["unknown", "succeeded", "succeeded"],
                             writes=1, lookups=1))
    p.require(p.pilot.digest(record["results"]) == p.pilot.digest(dict.fromkeys(p.PANEL, expected)),
              "missing or divergent fixture result")


def historical(bank):
    old_report = json.loads(p.pilot32.SUMMARY.read_bytes())
    p.require(p.pilot32.report() == old_report, "historical report drift")
    old = json.loads(p.pilot32.TRIAL.read_bytes())
    meta = json.loads(p.pilot32.LOCK.read_bytes())
    p.require(old["state"] == "complete" and old["mode"] == "live", "incomplete historical data")
    selected = {}
    for name in p.PANEL:
        rows = {r["id"]: r for r in old["rows"][name]}
        score = p.audit(name, meta, [rows[c["id"]] for c in bank], bank)
        selected[name] = {key: score[key] for key in ("strict_by_case", "context_loss", "extra_question",
                                                       "unexpected_handoff", "billing")}
    return dict(version="0.32", code=old["code"], controls_only=selected)


if __name__ == "__main__":
    meta = json.loads(p.LOCK.read_bytes())
    p.require(meta == p.plan(), "0.33 input drift")
    bank = p.suite()
    check(json.loads(p.OFFLINE.read_bytes()), meta, bank)
    print("0.33 offline lifecycle OK. No API calls.")
    print(json.dumps(historical(bank), indent=2))
