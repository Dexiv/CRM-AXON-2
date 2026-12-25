"""Re-test failures and two price-context variants on a separate revision.

The first trial remains immutable. Never re-spend its budget.
"""
from decimal import Decimal
import json
import sys
from unittest.mock import patch

import stage40 as first
from stage40 import OUT, PANEL, BUDGET, pilot, require
from check_flow39 import ledger

PLAN, OFFLINE, TRIAL = [OUT/(k+"40.json") for k in ("recheckPlan","recheckOffline","recheck")]
initial_bank, initial_plan, initial_check = first.items, first.plan, first.check
initial_trial, initial_lock = first.TRIAL, first.PLAN


def load(path):
    return json.loads(path.read_bytes())


def history():
    record,meta=load(initial_trial),load(initial_lock)
    require(record["live"] and record["state"]=="complete" and record["plan"]==meta,"partial series")
    require(meta["bank"]==pilot.digest(initial_bank()) and meta["budget_usd"]==BUDGET,"bank or limits")
    for n in PANEL:
        calls=[c for row in record["rows"][n] for t in row["steps"] for c in t.get("calls",[])]
        require(ledger(meta,n,calls,True,Decimal(0))==Decimal(record["spent"][n]),"prior cost")
    return record


def cases():
    # Retain the old consultation wording checks at indexes zero and one.
    bank=initial_bank()
    failed={r["id"] for rows in history()["rows"].values() for r in rows if not r["completed"]}
    selected=bank[:2]+[s for s in bank[2:] if s["id"] in failed or s["id"]=="sport_40_aside"]
    return selected+[
        dict(id="sport_40_reverse",profile="sport",draft={"participants":2},turns=[
            ["Напомни первоначальную сумму.", "total:1","Демо. Поданная заявка №1. Сумма 9000.00 KGS."],
            ["А теперь, когда нас меньше, какая разница?", "compare:1",
             "Демо. Поданная заявка №1 — 9000.00 KGS. Черновик №2 — 6000.00 KGS. На 3000.00 KGS дешевле."],
            ["И только новую сумму, плиз.", "draft:1","Демо. Черновик №2 — 6000.00 KGS."]]),
        dict(id="sport_40_one_more",profile="sport",turns=[
            ["If another friend joined us, what would we pay in total? This is just a what-if.",
             "estimate","Демо. Предварительный расчёт по заявке №1. Число участников — 4. Итого 12000.00 KGS. На 3000.00 KGS дороже.",
             "participants","+1N"]])]


def plan():
    meta=initial_plan()
    record=history()
    meta["scripts"]["recheck40.py"]=pilot.file_hash(first.FOLDER/"recheck40.py")
    meta.update(prior=record["spent"], prior_hash=pilot.digest(record), prior_code=record["plan"]["code"],
                remaining={n:str(Decimal(BUDGET[n])-Decimal(record["spent"][n])) for n in PANEL})
    require(meta["prior_code"]!=meta["code"],"identical version")
    return meta


def checked(record,meta,live):
    result=initial_check(record,meta,live)
    for n in PANEL:
        calls=[c for r in record["rows"][n] for s in r["steps"] for c in s.get("calls",[])]
        prior=Decimal(meta["prior"][n])
        cost=ledger(meta,n,calls,live,prior)
        require(cost==Decimal(result[n]["usd"]),"round cost")
        result[n]["combined_usd"]=str(prior+cost)
    return result


def run(mode):
    with patch.multiple(first,items=cases,plan=plan,check=checked,PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        first.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--report"],["--freeze"],["--live"]),"arguments")
    run(sys.argv[1] if len(sys.argv)>1 else "")

