"""AXON 0.33. Regressions through acceptance and reconciliation on a disposable database."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
import sys
from unittest.mock import patch
from uuid import uuid4

from pilot29 import (FOLDER, OUT, PANEL, PROFILES, QUESTIONS, Observed, audit,
                     credentials, frozen, measure, pilot, publish, require, summarize, write_new)
import pilot32

LOCK = OUT/"plan33.json"
TRIAL = OUT/"trial33.json"
SUMMARY = OUT/"report33.json"
OFFLINE = OUT/"offline33.json"
BUDGET = {"openai":"0.030","anthropic":"0.045"}
CONTROLS = ("hotel_32_shorter", "sport_32_fewer", "hotel_32_ky_alone")


def suite(offline=False):
    bank = {c["id"]: c for c in pilot32.suite(offline)}
    return [bank[key] for key in CONTROLS]


def plan():
    parent, bank = pilot32.plan(), suite()
    scripts = parent["scripts"] | {"pilot33.py": pilot.file_hash(FOLDER/"pilot33.py")}
    return dict(parent, scripts=scripts, ids=list(CONTROLS), cases=pilot.digest(bank),
                budget=BUDGET, max_calls=3*sum(len(c["turns"]) for c in bank), new=0)


def observe(case, admin, meter):
    captured = []
    original = pilot.post

    def capture(client, url, data):
        result = original(client, url, data)
        if data.get("action") == "message" and result.get("offer"):
            captured.append((client, url, result["offer"]))
        return result

    with patch.object(pilot, "post", new=capture):
        row = measure(case, admin, meter)
    return row, captured


def exercise(admin, captured, case):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Membership
    from axon.lab.fulfilment import Result, simulate
    from axon.test_confirmations33 import Source
    from axon.test_api import accept

    expected = [t["quote_kgs"] for t in case["turns"] if t.get("quote_kgs")]
    require([str(o["total"]) for _, _, o in captured] == expected, "incorrect offer chain")
    client, url, offer = captured[-1]
    with patch("django.utils.timezone.now", new=pilot.DialogueClock()):
        case_id = admin.get(url).json()["case_id"]
        for _, _, old in captured[:-1]:
            stale = client.post(url, accept(old), content_type="application/json")
            require(stale.status_code == 409, "old quote accepted")
        data = accept(offer)
        first = pilot.post(client, url, data)
        require(first["stage"] == "requested" and pilot.post(client, url, data)["duplicate"],
                "consent not idempotent")
        endpoint = pilot.BASE + "/cases/" + case_id + "/confirmation"
        state = admin.get(endpoint).json()
        require(state["submitted"] and state["simulation"] and state["offer_id"] == offer["id"]
                and not state["operations"], "unexpected confirmation")
        with transaction.atomic():
            actor = Membership.objects.get(tenant=scope("nomad-lab"), role="admin", user__username="demo")
        cmd = dict(event_id=str(uuid4()), offer_id=state["offer_id"],
                   expected_case_revision=state["case_revision"], expected_deal_revision=state["deal_revision"])
        adapter = Source()
        def attempt():
            return simulate("nomad-lab", case_id, actor.pk, cmd, adapter)
        states = [attempt()]
        pending, = admin.get(pilot.BASE + "/confirmations").json()["operations"]
        require(pending["case_id"] == case_id and pending["review_required"], "missing review")
        adapter.reply = Result(adapter.writes[0], "succeeded", str(uuid4()))
        states.extend([attempt(), attempt()])
        final, = admin.get(endpoint).json()["operations"]
        require(final["id"] == pending["id"] and final["state"] == "succeeded"
                and not admin.get(pilot.BASE + "/confirmations").json()["operations"]
                and len(adapter.writes) == 1 and adapter.writes == adapter.lookups
                and states == ["unknown", "succeeded", "succeeded"], "incorrect resolution")
        return dict(stale_rejected=len(captured)-1, duplicate=True, states=states,
                    writes=len(adapter.writes), lookups=len(adapter.lookups))


def report():
    meta = json.loads(LOCK.read_bytes())
    require(meta == dict(plan(),code=meta["code"]), "criteria drift")
    record = json.loads(TRIAL.read_bytes())
    require(all(record[k]==v for k,v in meta.items()) and record["mode"]=="live"
            and record["state"] in ("complete","stopped")
            and set(record["rows"])==set(PANEL)==set(record["stopped"])
            and (record["state"]=="stopped")==any(record["stopped"].values()), "unexpected record")
    bank = suite()
    results = {}
    for name in PANEL:
        rows = record["rows"][name]
        require(len(rows)==len(bank) or record["stopped"][name], "missing cases")
        score = audit(name,meta,rows,bank)
        completed = {}
        for case, row in zip(bank, rows):
            lifecycle = row.get("lifecycle")
            if score["strict_by_case"][row["id"]]:
                stale = sum(bool(t.get("quote_kgs")) for t in case["turns"]) - 1
                require(lifecycle == dict(stale_rejected=stale, duplicate=True, writes=1, lookups=1,
                                          states=["unknown", "succeeded", "succeeded"]), "lifecycle drift")
            else:
                require(lifecycle is None, "action after failed dialogue")
            completed[row["id"]] = bool(lifecycle and score["strict_by_case"][row["id"]])
        results[name] = dict(score, lifecycle=completed)
    return dict(code=meta["code"],source=frozen(meta["code"]),trial=pilot.file_hash(TRIAL),
                plan=pilot.file_hash(LOCK),state=record["state"],results=results)


def run(mode):
    live = mode=="--live"
    bank,meta = suite(not live),plan()
    tmp = TRIAL.with_suffix(".tmp")
    if live:
        require(not any(p.exists() for p in (TRIAL,tmp,SUMMARY))
                and json.loads(LOCK.read_bytes())==meta,"changed or used plan")
        frozen(meta["code"])
        keys = credentials()
        write_new(TRIAL,dict(meta,state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
    accepted = []
    meters = {n:Observed(n,keys[n],live=live,max_calls=meta["max_calls"],budget=Decimal(BUDGET[n]))
              for n in PANEL}
    for m in meters.values():
        m.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}

    def save(state):
        record = dict(meta,mode="live",state=state,rows=rows,postgres=postgres,
                      stopped={n:m.stop for n,m in meters.items()},time=datetime.now(timezone.utc).isoformat())
        write_new(tmp,record)
        os.replace(tmp,TRIAL)

    with patch.dict(pilot.pilot_expectations.QUESTIONS,QUESTIONS), pilot.database() as (admin,profiles,postgres):
        require(profiles==pilot.APPROVED_PROFILES and publish(admin)==PROFILES,"profile drift")
        for i,case in enumerate(bank):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                m = meters[n]
                if m.stop:
                    continue
                row, captured = observe(case, admin, m)
                if row["passed"] and (not live or summarize(n, [case], [row])["strict_passed"] == 1):
                    accepted.append((row, captured, case))
                rows[n].append(row)
                print(n,case["id"],row["passed"],len(row["turns"]),len(m.calls),m.spent,m.stop,flush=True)
                if live:
                    save("partial")
                require(m.stop!="side_effect","unexpected operation")
        # The dialogue observer checks the whole database for side effects.
        # Only after every dialogue has finished do we submit consent.
        for row, captured, case in accepted:
            row["lifecycle"] = exercise(admin, captured, case)
            print(case["id"], row["lifecycle"], flush=True)
    require(plan()==meta,"changed inputs")
    if live:
        save("stopped" if any(m.stop for m in meters.values()) else "complete")
        write_new(SUMMARY,report())
    else:
        require(all(len(rs)==len(bank) and all(r["passed"] for r in rs) for rs in rows.values()),
                "reference failure")
        if mode=="--freeze":
            with patch.object(pilot32, "LOCK", LOCK):
                pilot32.freeze(meta)
            write_new(OFFLINE, dict(code=meta["code"], mode="offline", postgres=postgres,
                      external_calls=0, plan=pilot.file_hash(LOCK), source=frozen(meta["code"]),
                      results={n:[dict(id=r["id"], turns=len(r["turns"]), **r["lifecycle"])
                                  for r in rs] for n, rs in rows.items()}))


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"],["--report"]),"unexpected options")
    if "--report" in sys.argv:
        if SUMMARY.exists():
            require(json.loads(SUMMARY.read_bytes())==report(),"changed report")
        else:
            write_new(SUMMARY,report())
    else:
        run(sys.argv[1] if len(sys.argv)>1 else "")
