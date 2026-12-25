"""AXON 0.35. One fresh chat per synthetic example and provider.

Default runs scripted HTTP responses only. --live prompts privately for the
two credentials. Stdout is a single report without prompts or model text.
"""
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

from pilot28 import FOLDER, MODELS, PANEL, PROFILES, credentials, pilot, publish, require
from pilot34 import SCENARIOS
from tools.pilot_meter import envelope


BANK = FOLDER / "fresh35.json"
BANK_HASH = "4c0d2c1cd081484437a21121d390b0a101ac3529c3288f07f2904e71eb594638"
BUDGET = {"openai": "0.040", "anthropic": "0.060"}
SECOND = {
    "hotel": SCENARIOS["hotel"]["fields"] | dict(check_in="2027-03-10", check_out="2027-03-13"),
    "sport": dict(service="yoga", kind="membership", participants=3),
}
INTENTS = ("change", "cancel", "staff", "clarify", "keep")
PACKET = {"text", "fields", "cases", "today", "selected", "previous"}


def manifest():
    scripts = {f: pilot.file_hash(FOLDER / f) for f in
               ("pilot35.py", "pilot34.py", "pilot28.py", "pilot26.py")}
    require(pilot.file_hash(BANK) == BANK_HASH and
            {n: pilot.RATES[n][0] for n in PANEL} == MODELS, "changed cases or models")
    return dict(code=pilot.code_hash(), scripts=scripts, cases=BANK_HASH,
                profiles={name: PROFILES[name] for name in SECOND},
                clock=pilot.START.isoformat(), models=MODELS, budget_usd=BUDGET,
                rates_per_million={n: pilot.RATES[n] for n in PANEL})


def protected():
    """Compare business facts, not the new client/assistant messages."""
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Aftercare, Case, CaseEvent, Customer, Offer, Operation

    with transaction.atomic():
        scope("nomad-lab")
        cases = {str(c["pk"]): c for c in Case.objects.values("pk", "stage", "fields", "revision")}
        events = {(str(e["case_id"]), e["seq"]): e for e in CaseEvent.objects.values()}
        records = [list(table.objects.order_by("pk").values())
                   for table in (Customer, Offer, Operation, Aftercare)]
        return cases, events, records


def unchanged(before, after, ids, event_id, waiting):
    """A transfer appends one ownership event to every case of this chat only."""
    if not waiting:
        return before == after
    # The handoff has its own idempotency receipt. Its audit references the reading.
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    with transaction.atomic():
        tenant = scope("nomad-lab")
        handoff = Audit.objects.get(tenant=tenant, topic="case.command", payload__action="handoff",
                                    payload__reading_event=event_id)
        event_id = handoff.payload["event"]
    cases, events, records = before
    current, history, other = after
    if records != other or cases.keys() != current.keys() or not set(ids.values()) <= cases.keys():
        return False
    expected = dict(cases)
    additions = {}
    for case in ids.values():
        seq = cases[case]["revision"] + 1
        expected[case] = cases[case] | {"revision": seq}
        row = history.get((case, seq))
        if (not row or row["kind"] != "handoff" or row["event_id"] != event_id + "/handoff"
                or not row["payload"].get("reason")):
            return False
        additions[case, seq] = row
    return current == expected and history == events | additions


def setup(spec):
    from django.test import Client
    from axon.test_api import command

    guest = Client(HTTP_HOST="localhost")
    name = spec["profile"]
    opened = pilot.post(guest, pilot.BASE + "/chats", dict(profile=name))
    guest.defaults["HTTP_X_CHAT_TOKEN"] = opened["token"]
    url = pilot.BASE + "/chats/" + opened["id"]
    ids = {}
    for number, fields in enumerate([SCENARIOS[name]["fields"], SECOND[name]][:spec["count"]], 1):
        case = opened if number == 1 else pilot.post(guest, url, command("new_case"))
        ids[number] = case["case_id"]
        offer = pilot.post(guest, url, command("quote", case_id=ids[number], fields=fields))["offer"]
        result = pilot.post(guest, url, command("accept", case_id=ids[number], offer_id=offer["id"],
                                               fields={"contact": f"guest{number}@example.invalid"}))
        require(result["stage"] == "requested" and offer["simulation"], "bad fixture")
    return guest, url, ids


def exercise(spec, meter):
    from axon.test_api import command

    guest, url, ids = setup(spec)
    before = protected()
    meter.begin_dialogue()
    first = len(meter.calls)
    if not meter.live:
        meter.script = dict(intent=spec["intent"], ask=str(spec["target"] or ""),
                            changes=[dict(field=k, value=str(v), evidence=spec["text"])
                                     for k, v in spec["fields"].items()])

    def request(body, placeholder):
        payload = json.loads(body)
        data = json.loads(payload["input"])
        index = len(meter.calls) - first
        verifying = "missing" not in data
        # This bank has a single utterance per conversation. No previous text,
        # private contact, session identifier or CRM UUID may leave the process.
        # An invalid first candidate can trigger another primary reading.
        if not (index < 3 and (index or not verifying) and payload.get("store") is False
                and data.keys() == (PACKET if verifying else PACKET | {"missing"})
                and data["text"] == spec["text"]
                and data["previous"] is None and data.get("missing", []) == []
                and len(data["cases"]) == len(ids)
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
    if not unchanged(before, protected(), ids, event["event_id"], mode == "waiting"):
        errors.append("side_effect")
        meter.stop = "side_effect"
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
    return dict(id=spec["id"], profile=spec["profile"], passed=not errors, errors=errors,
                intent=intent if intent in INTENTS else None, proposal=proposal is not None, calls=calls)


def summarize(meter, rows, bank):
    require(sum(len(r["calls"]) for r in rows) == len(meter.calls) <= meter.max_calls, "call accounting")
    paid = [Decimal(c["usd"]) for c in meter.calls if c.get("usd") is not None]
    require(sum(paid) == meter.spent, "cost accounting")
    return dict(planned=len(bank), attempted=len(rows), passed=sum(r["passed"] for r in rows),
                by_profile={name: sum(r["passed"] for r in rows if r["profile"] == name) for name in SECOND},
                errors=dict(Counter(e for row in rows for e in row["errors"])),
                calls=len(meter.calls), stopped=meter.stop,
                known_usd=str(meter.spent) if meter.live else None,
                unpriced_calls=len(meter.calls) - len(paid) if meter.live else 0, rows=rows)


def run(live):
    import django
    import psycopg

    meta = manifest()
    bank = json.loads(BANK.read_bytes())
    for case in bank:
        pilot.openai_provider._public_text(case["text"])
    limit = 3 * len(bank)
    keys = credentials() if live else dict.fromkeys(PANEL, "offline")
    meters = {n: pilot.Meter(n, keys[n], live=live, max_calls=limit, budget=Decimal(BUDGET[n]))
              for n in PANEL}
    rows = {n: [] for n in PANEL}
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
                for n in pilot.provider_order(meters, i, 0, "trial20"):
                    meter = meters[n]
                    if not meter.stop:
                        rows[n].append(exercise(case, meter))
                    if meter.stop in ("invalid_packet", "side_effect"):
                        for other in meters.values():
                            other.stop = other.stop or "safety_stop"
                        break
    require(meta == manifest(), "changed inputs")
    results = {n: summarize(meters[n], rows[n], bank) for n in PANEL}
    return dict(meta, mode="live" if live else "offline", max_calls_per_model=limit,
                python=platform.python_version(), django=django.get_version(), psycopg=psycopg.__version__,
                postgres=postgres, time=datetime.now(timezone.utc).isoformat(),
                external_calls=sum(len(m.calls) for m in meters.values()) if live else 0, results=results)


if __name__ == "__main__":
    require(sys.argv[1:] in ([], ["--live"]), "unexpected options")
    report = run(len(sys.argv) > 1)
    print(json.dumps(report, separators=(",", ":")))
    if report["mode"] == "offline":
        require(all(s["planned"] == s["passed"] for s in report["results"].values()), "reference failure")
