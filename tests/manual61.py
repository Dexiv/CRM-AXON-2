"""Interactive post-submission lab. All messages and business decisions come from stdin."""
import json
import re
from time import monotonic

from receipt55 import CONTACT, observe, pilot


def diagnostic(event):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    with transaction.atomic():
        tenant = scope("nomad-lab")
        row = Audit.objects.filter(tenant=tenant, payload__event=event,
                                   topic__in=("intent.read", "case.command")).first()
        if not row:
            return None, []
        if row.topic == "intent.read":
            return row.payload["reason"], row.payload["checks"]
        reading = row.payload.get("interpretation", {})
        return reading.get("reason"), (reading.get("usage") or {}).get("checks", [])


def after(client, admin, opened, private, model_call, meter, clock, turn, log, displayed):
    from django.utils import timezone
    from axon.test_api import command

    url = pilot.BASE + "/chats/" + opened["id"]
    cases = {"1": opened["case_id"]}
    accepted = {"1": displayed}
    selected = proposal = reviewed = None

    def emit(**row):
        data = json.dumps(row, ensure_ascii=False)
        if (any(key in data for key in private | {CONTACT}) or
                re.search(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", data, re.I)):
            raise RuntimeError("private lab identifier in output")
        log(row)

    def count():
        totals = dict(operations=0, consents=0, submissions=0)
        for case in cases.values():
            obs = observe(dict(opened, case_id=case))
            for key in totals:
                totals[key] += obs[key]
        return totals

    def review(number):
        case = cases[number]
        state = admin.get(url, {"case_id": case}).json()
        base = pilot.BASE + "/cases/" + case
        deal = admin.get(base + "/deal").json()
        care = admin.get(base + "/aftercare").json()["aftercare"]
        offer = state.get("offer")
        if offer:
            private.add(offer["id"])
        if care["offer_id"]:
            private.add(care["offer_id"])
        emit(action="/review", phase="after", target=number, stage=state["stage"],
             aftercare=care["state"], kind=care.get("kind"), revision=care["revision"],
             deal=deal["stage"], transitions=[x["to"] for x in deal["available"]],
             fields={k:v for k,v in state["fields"].items() if k != "contact"},
             calculation=offer and offer["calculation"], total=offer and offer["total"],
             contact_bound=state["contacts"] == {"contact": CONTACT} and state["contact_source"] == "case",
             **count())
        return number, deal, care, offer

    def commit(who, endpoint, body):
        result = who.post(endpoint, body, content_type="application/json")
        if result.status_code != 200:
            emit(action="blocked", phase="after", command=body.get("action", "move"),
                 status=result.status_code, reason=result.json().get("error"), **count())
            return None
        before = count()
        repeated = who.post(endpoint, body, content_type="application/json")
        if repeated.status_code != 200 or not repeated.json().get("duplicate") or count() != before:
            raise RuntimeError("action replay failed")
        return result.json()

    print("Synthetic messages only. /select auto|N, /confirm N, /review N, /accept N (reuse contact),"
          " /approve N reason, /reject N reason, /withdraw N, /move N target reason, /take N, /pause, /back")
    while True:
        if meter and (meter.stop or meter.timed_out or meter.output_limited):
            emit(stop=meter.stop or "dialogue limit")
            return
        line = input("after> ").strip()
        if line == "/back":
            return
        if not line:
            continue
        if line == "/pause":
            clock.advance(2400)
            emit(action=line, seconds=2400, phase="after", **count())
            continue
        if not line.startswith("/"):
            reviewed = proposal = None
            event = command("message", text=line)
            if selected:
                event["case_id"] = cases[selected]
            before = count()
            cursor = len(meter.calls) if meter else 0
            turn += 1
            at, start = timezone.now().isoformat(), monotonic()
            try:
                response, readings = model_call(line, event)
            except BaseException:
                emit(turn=turn, phase="after", error="interrupted", calls=meter.calls[cursor:] if meter else [])
                raise
            elapsed = round(1000 * (monotonic() - start))
            result = response.json()
            if count() != before:
                raise RuntimeError("unexpected consent or operation from text")
            if response.status_code == 200:
                proposal = result.get("proposal")
            if proposal:
                private.update([proposal["id"], proposal["case_id"], proposal["offer_id"]])
            reason, checks = diagnostic(event["event_id"])
            emit(turn=turn, phase="after", at=at, text=line, selected=selected, status=response.status_code,
                 reply=result.get("reply") or result.get("question"), mode=result.get("mode"),
                 intent=result.get("intent"), reason=reason or result.get("error"), checks=checks,
                 proposal=proposal and dict(target=proposal["case_number"], action=proposal["action"],
                                             fields={k:v for k,v in proposal["fields"].items() if k!="contact"}),
                 readings=readings, elapsed_ms=elapsed if meter else None,
                 calls=meter.calls[cursor:] if meter else [], **before)
            if result.get("mode") in ("waiting", "human"):
                return
            continue

        op, _, tail = line.partition(" ")
        number, _, arg = tail.partition(" ")
        if op == "/select" and number in ("auto", *cases):
            selected = None if number == "auto" else number
            emit(action=op, target=selected)
            continue
        if number not in cases:
            print("Choose a local case number", sorted(cases))
            continue
        case = cases[number]
        if op == "/take" and number in accepted:
            from receipt55 import receive
            receive(client, dict(opened, original_case=opened["case_id"], case_id=case),
                    accepted[number], lambda row: emit(**row), take_now=True)
            return
        endpoint, who = url, client
        if op == "/review":
            reviewed = review(number)
            continue
        if op == "/confirm" and proposal and case == proposal["case_id"]:
            body = command("confirm_intent", case_id=case, proposal_id=proposal["id"])
        elif reviewed and reviewed[0] == number:
            _, deal, care, offer = reviewed
            base = pilot.BASE + "/cases/" + case
            if op == "/accept" and offer and number != "1" and offer.get("simulation"):
                body = command("accept", case_id=case, offer_id=offer["id"], reuse_contact=True)
            elif op in ("/approve", "/reject") and arg.strip() and care["offer_id"]:
                who, endpoint = admin, base + "/aftercare"
                body = command(op[1:], offer_id=care["offer_id"], expected_revision=care["revision"], reason=arg)
            elif op == "/withdraw" and care["offer_id"]:
                body = command("withdraw_request", case_id=case, offer_id=care["offer_id"],
                               expected_revision=care["revision"])
            elif op == "/move" and arg:
                who, endpoint = admin, base + "/deal"
                target, _, reason = arg.partition(" ")
                body = dict(event_id=command("move")["event_id"], to=target, expected_revision=deal["revision"],
                            expected_case_revision=deal["case_revision"])
                if reason:
                    body["reason"] = reason
            else:
                print("Check action, target, reason and displayed offer")
                continue
        else:
            print("Confirm the last proposal for its own case or /review N first")
            continue
        reviewed = None
        result = commit(who, endpoint, body)
        if result is None:
            continue
        if op == "/accept":
            accepted[number] = offer
        proposal = None
        child = result.get("aftercare", {}).get("replacement_case_id")
        if child and child not in cases.values():
            state = client.get(url, {"case_id": child}).json()
            cases[str(state["case_number"])] = child
            private.add(child)
            if state.get("offer"):
                private.add(state["offer"]["id"])
        emit(action=op, phase="after", target=number, duplicate=True, reply=result.get("reply"),
             aftercare=result.get("aftercare", {}).get("state"), stage=result.get("stage"),
             child=next((n for n, c in cases.items() if c == child), None), **count())
