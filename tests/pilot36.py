"""Paired post-submission pilot. Offline by default. No credentials in artifacts."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from functools import partial
import json
import os
import platform
import re
import subprocess
import sys
from unittest.mock import patch

from pilot28 import OUT, GUIDES, GUIDE_HASH, write_new
from pilot35 import (BANK, BUDGET, FOLDER, INTENTS, PACKET, PANEL, PROFILES, SCENARIOS,
                     SECOND, credentials, envelope, manifest, pilot, protected, publish,
                     require, setup, unchanged)
from tools.pilot_meter import price, percentile

LOCK, OFFLINE, TRIAL, REPORT = [OUT / (s + "36.json") for s in ("plan","offline","trial","report")]


def suite():
    fresh = json.loads((FOLDER/"fresh36.json").read_bytes())
    edges = json.loads((FOLDER/"edges36.json").read_bytes())
    controls = [dict(id=s["id"], profile=s["profile"], count=s["count"],
                     turns=[{k:s[k] for k in ("text","intent","target","fields")}])
                for s in json.loads(BANK.read_bytes())]
    bank = [dict(s, group=group) for group, cases in (
        ("context", fresh), ("edge", edges), ("control", controls)) for s in cases]
    require(len(bank) == len({s["id"] for s in bank}) == 20, "bank size")
    for case in bank:
        require(1 <= len(case["turns"]) <= 2 and case["count"] in (1,2), "bad fixture")
        for t in case["turns"]:
            pilot.openai_provider._public_text(t["text"])
            require(t["intent"] in INTENTS and bool(t["fields"]) == (t["intent"] == "change")
                    and (t["target"] is not None) == (t["intent"] in ("change","cancel"))
                    and (not t["target"] or 1 <= t["target"] <= case["count"]), "bad target")
    return bank


def plan():
    meta = manifest()
    require(pilot.file_hash(GUIDES) == GUIDE_HASH, "policy drift")
    meta["scripts"].update({p.name:pilot.file_hash(p) for p in FOLDER.glob("*.py")
                            if p.stem.startswith(("pilot","bank","metrics"))})
    bank = suite()
    count = sum(len(s["turns"]) for s in bank)
    require(count == 28, "bank turns")
    return json.loads(json.dumps(dict(meta, guides=GUIDE_HASH, bank=pilot.digest(bank),
                cases_per_model=len(bank), turns_per_model=count, max_calls_per_model=3*count,
                pass_rule="all turns, exact intent/reason/mode/target/action/fields, no side effects",
                groups=dict(Counter(s["group"] for s in bank)))))


def public_cases(name, count):
    return [dict(number=i, facts=facts) for i, facts in enumerate(
        [SCENARIOS[name]["fields"], SECOND[name]][:count], 1)]


def audit(event):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    with transaction.atomic():
        tenant = scope("nomad-lab")
        row = Audit.objects.get(tenant=tenant, topic="intent.read", payload__event=event)
        return row.payload["reason"]


def turn(spec, meter, chat, previous, old):
    from axon.test_api import command

    guest, url, ids = chat
    before = protected()
    first = len(meter.calls)
    if not meter.live:
        meter.script = dict(intent=spec["intent"], ask=str(spec["target"] or ""),
                            changes=[dict(field=k, value=str(v), evidence=previous or spec["text"])
                                     for k, v in spec["fields"].items()])

    def request(body, placeholder):
        payload = json.loads(body)
        data = json.loads(payload["input"])
        index = len(meter.calls) - first
        verifying = "missing" not in data
        if not (index < 3 and (index or not verifying) and payload.get("store") is False
                and data.keys() == (PACKET if verifying else PACKET | {"missing"})
                and data["text"] == spec["text"]
                and data["previous"] == previous and data["selected"] is None and data.get("missing", []) == []
                and data["cases"] == public_cases(spec["profile"], len(ids))
                and not re.search(r"\bcontact\b", payload["input"], re.I)
                and not re.search(rb"@|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", body, re.I)
                and guest.defaults["HTTP_X_CHAT_TOKEN"].encode() not in body):
            meter.stop = "invalid_packet"
            raise ValueError("invalid_packet")
        result = meter.request(body, placeholder)
        if not meter.live and verifying:
            # The legacy field verifier clears ask. Here it is the case
            # number and must be supplied independently on both readings.
            verified = pilot.openai_provider._answer(result, ("intent", "changes", "ask"))
            return envelope(verified | {"ask": meter.script["ask"]}, {})
        return result

    event = command("message", text=spec["text"])
    with patch.dict(os.environ, AXON_OPENAI_MODEL=meter.model, AXON_OPENAI_API_KEY="pilot-only"), \
            patch.object(pilot.openai_provider, "_post", new=request):
        result = pilot.post(guest, url, event)
    calls = meter.calls[first:]
    errors = []
    intent, mode, proposal = result.get("intent"), result.get("mode"), result.get("proposal")
    if old:
        replay = command("confirm_intent", case_id=old["case_id"], proposal_id=old["id"])
        if guest.post(url, replay, content_type="application/json").status_code != 409:
            errors.append("stale_proposal")
            meter.stop = "side_effect"
    if not unchanged(before, protected(), ids, event["event_id"], mode == "waiting"):
        errors.append("side_effect")
        meter.stop = "side_effect"
    reason = audit(event["event_id"])
    if reason != "interpreted":
        errors.append("nonsemantic_decision")
    if intent == "clarify" and spec["intent"] != "clarify":
        errors.append("extra_clarification")
    target = spec["target"]
    if not (result.get("reply") or "").strip():
        errors.append("empty_reply")
    if intent != spec["intent"]:
        errors.append("intent")
    if mode != ("waiting" if spec["intent"] == "staff" else "auto"):
        errors.append("unexpected_handoff" if mode == "waiting" else "mode")
    if proposal is not None and target is None:
        errors.append("unexpected_proposal")
    elif target is not None:
        if not proposal:
            errors.append("missing_proposal")
        else:
            if not proposal.get("id") or proposal.get("action") != "request_" + spec["intent"]:
                errors.append("action")
            if (type(proposal.get("case_number")) is not int or proposal["case_number"] != target
                    or proposal.get("case_id") != ids[target]):
                errors.append("wrong_target")
            if pilot.digest(proposal.get("fields")) != pilot.digest(spec["fields"]):
                errors.append("fields")
    checks = [c["verification"] for c in calls]
    if not (1 <= len(calls) <= 3 and not checks[0] and checks == sorted(checks)
            and (checks[-1] or (proposal is None and intent != "staff"))):
        errors.append("read_count")
    if any(c["status"] != "ok" for c in calls) or meter.stop:
        errors.append("provider_or_gate")
    return proposal, dict(passed=not errors, errors=errors, reason=reason, waiting=mode=="waiting",
                stale_checked=bool(old),
                previous=previous is not None,
                intent=intent if intent in INTENTS else None, proposal=proposal is not None, calls=calls)


def exercise(case, meter):
    chat = setup(case)
    meter.begin_dialogue()
    turns, previous, old = [], None, None
    for spec in case["turns"]:
        old, row = turn(dict(spec, profile=case["profile"]), meter, chat, previous, old)
        turns.append(row)
        if meter.stop or row["waiting"] or meter.output_limited:
            break
        previous = (spec["text"] if row["intent"] == "clarify" and row["reason"] in
                    ("interpreted","disagreement","invalid_reading") else None)
    errors = [e for t in turns for e in t["errors"]]
    if len(turns) != len(case["turns"]):
        errors.append("blocked")
    return dict(id=case["id"], profile=case["profile"], group=case["group"],
                passed=not errors, errors=errors, turns=turns)


def summary(name, rows, live):
    bank = suite()
    require(len(rows) <= len(bank), "extra dialogues")
    for r, expected in zip(rows,bank):
        require(all(r[k] == expected[k] for k in ("id","profile","group")), "case order")
        require(1 <= len(r["turns"]) <= len(expected["turns"]), "turn count")
        errors = []
        for index, (t, spec) in enumerate(zip(r["turns"], expected["turns"])):
            require(t["passed"] == (not t["errors"]) and len(t["calls"]) <= 3, "turn verdict")
            require(t["stale_checked"] == bool(index and r["turns"][index-1]["proposal"]), "stale check")
            if t["passed"]:
                require(t["intent"] == spec["intent"] and t["reason"] == "interpreted"
                        and t["waiting"] == (spec["intent"] == "staff")
                        and t["proposal"] == bool(spec["target"]) and t["calls"]
                        and all(c["status"]=="ok" for c in t["calls"]), "decision")
            errors.extend(t["errors"])
        if len(r["turns"]) < len(expected["turns"]):
            errors.append("blocked")
        require(r["errors"] == errors and r["passed"] == (not errors), "dialogue verdict")
    turns = [t for r in rows for t in r["turns"]]
    calls = [c for t in turns for c in t["calls"]]
    paid = []
    for c in calls:
        if live and c.get("usd") is not None:
            cost = price(name, c)
            require(c["resolved_model"] == pilot.RATES[name][0] and cost == Decimal(c["usd"]), "rate")
            paid.append(cost)
    require(sum(paid) <= Decimal(BUDGET[name]), "budget")
    def scores(k):
        return {v:dict(passed=sum(r["passed"] for r in rows if r[k]==v),
                       attempted=sum(r[k]==v for r in rows), planned=sum(r[k]==v for r in bank))
                for v in sorted({r[k] for r in bank})}
    elapsed = [sum(c["ms"] for c in t["calls"]) for t in turns if t["calls"]]
    return dict(planned=len(bank), attempted=len(rows), passed=sum(r["passed"] for r in rows),
                by_group=scores("group"), by_profile=scores("profile"), turns=len(turns),
                passed_turns=sum(t["passed"] for t in turns), calls=len(calls),
                errors=dict(Counter(e for r in rows for e in r["errors"])),
                failures=[r["id"] for r in rows if not r["passed"]],
                handoffs=sum(t["waiting"] for t in turns),
                stale_checks=sum(t["stale_checked"] for t in turns),
                incorrect_proposals=sum(bool(set(t["errors"]) & {
                    "wrong_target","action","fields","unexpected_proposal"}) for t in turns),
                proposals=sum(t["proposal"] for t in turns),
                model_ms_p50=percentile(elapsed,.50) if live else None,
                model_ms_p95=percentile(elapsed,.95) if live else None,
                known_usd=str(sum(paid, Decimal(0))) if live else None,
                unpriced_calls=len(calls)-len(paid) if live else 0)


def report(record):
    live = record["mode"] == "live"
    results = {n:summary(n, record["rows"][n], live) for n in PANEL}
    calls = sum(s["calls"] for s in results.values())
    cost = None
    if live and not any(s["unpriced_calls"] for s in results.values()):
        cost = str(sum(Decimal(s["known_usd"]) for s in results.values()))
    return dict(code=record["code"], plan=pilot.file_hash(LOCK) if live else None,
                trial=pilot.file_hash(TRIAL) if live else None,
                state=record["state"], stopped=record["stopped"], models=record["models"], results=results,
                total_usd=cost, external_calls=calls if live else 0)


def run(mode):
    import django
    import psycopg

    live = mode == "--live"
    bank, meta = suite(), plan()
    tmp = TRIAL.with_suffix(".tmp")
    if live:
        require(not any(p.exists() for p in (TRIAL,tmp,REPORT))
                and json.loads(LOCK.read_bytes()) == meta, "changed or used plan")
        keys = credentials()
        require(keys["openai"].startswith("sk-" + "proj-") and keys["anthropic"].startswith("sk-ant-"),
                "credential slots")
        write_new(TRIAL, dict(meta, state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
    ledger = {}
    meters = {n:pilot.Meter(n,keys[n],live=live,max_calls=meta["max_calls_per_model"],
                            budget=Decimal(BUDGET[n]), ledger=ledger) for n in PANEL}
    rows = {n:[] for n in PANEL}

    def snapshot(state):
        record = dict(meta, state=state, rows=rows, mode="live" if live else "offline",
                      python=platform.python_version(), django=django.get_version(),
                      postgres=postgres, psycopg=psycopg.__version__,
                      stopped={n:m.stop for n,m in meters.items()},time=datetime.now(timezone.utc).isoformat())
        if live:
            write_new(tmp,record)
            os.replace(tmp,TRIAL)
        return record

    with patch("tools.local.subprocess.run", partial(subprocess.run, stdout=sys.stderr)), \
            pilot.database() as (admin, initial, postgres):
        require(initial == pilot.APPROVED_PROFILES and publish(admin) == PROFILES, "profile drift")
        from django.db import transaction
        from axon.channels.http import scope
        with transaction.atomic():
            org = str(scope("nomad-lab").pk)
        with patch.dict(os.environ, AXON_MODEL_ORGS=org, AXON_AFTERCARE_ORGS=org), \
                patch("django.utils.timezone.now", return_value=pilot.START):
            for i, case in enumerate(bank):
                for n in pilot.provider_order(meters,i,0,"trial20"):
                    m = meters[n]
                    if m.stop:
                        continue
                    row = exercise(case,m)
                    rows[n].append(row)
                    print(n,case["id"],row["errors"],len(m.calls),m.spent,m.stop,flush=True)
                    if m.stop in ("invalid_packet","side_effect"):
                        for other in meters.values():
                            other.stop = other.stop or "safety_stop"
                    if live:
                        snapshot("partial")
    require(meta == plan(), "changed inputs")
    record = snapshot("stopped" if any(m.stop for m in meters.values()) else "complete")
    result = report(record)
    for n,m in meters.items():
        s = result["results"][n]
        require(s["calls"] == len(m.calls) and (not live or Decimal(s["known_usd"]) == m.spent),
                "meter mismatch")
    if live:
        write_new(REPORT,result)
    else:
        require(all(s["passed"]==len(bank) for s in result["results"].values()), "reference failure")
        if mode == "--freeze":
            write_new(OFFLINE,dict(record,summary=result))
            write_new(LOCK,meta)
    print(json.dumps(result))


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"],["--report"]), "unexpected options")
    if "--report" in sys.argv:
        trial = json.loads(TRIAL.read_bytes())
        require(json.loads(LOCK.read_bytes()) == plan(), "use the frozen version")
        require(all(trial[k]==v for k,v in json.loads(LOCK.read_bytes()).items()), "plan mismatch")
        require(json.loads(REPORT.read_bytes()) == report(trial), "report mismatch")
        print("Report verified")
    else:
        run(sys.argv[1] if sys.argv[1:] else "")
