"""Interactive comparison lab. One synthetic utterance at a time, no scripted clients or grader."""
import argparse
from contextlib import contextmanager, ExitStack
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
from secrets import token_hex
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stage49 import PROFILES, pilot, publish
from receipt55 import confirm, observe

FAMILY = dict(check_in="2026-12-21", check_out="2026-12-23", adults=2,
              children_ages="6", rooms=1, category="Twin")
CLASS = dict(service="yoga", kind="class", participants=3, session_id="slot-1")
PROVIDERS = ("openai", "anthropic")


def providers(live):
    if not live:
        return {"offline": None}
    ledger = {}
    result = {}
    long_session = os.environ.pop("AXON_MANUAL_SERIES", "") in ("58", "59", "71", "72", "73", "74", "75", "76", "77")
    for name in PROVIDERS:
        key = os.environ.pop("AXON_PILOT_" + name.upper(), "")
        if len(key.strip()) < 10:
            raise SystemExit("Use tools/pilot.ps1 -Mode Setup -Panel Core first.")
        result[name] = pilot.Meter(name, key, live=True, max_calls=72 if long_session else 48,
                                   budget=Decimal("0.04" if long_session else "0.02"),
                                   ledger=ledger, output_cap=2048, paired_limits=True)
    # Continuation of a manual series across code revisions. Deduct prior calls
    # and charges from the same limits; never extend a stopped trial.
    for name in os.environ.pop("AXON_MANUAL_PREVIOUS", "").split():
        if Path(name).name != name or not name.startswith("manual55-") or not name.endswith(".jsonl"):
            raise ValueError("invalid prior log")
        records = list(map(json.loads, (ROOT / "output" / name).read_bytes().splitlines()))
        if not records[0]["live"] or not records[-1].get("end") or any(records[-1]["stop"].values()):
            raise ValueError("incomplete prior run")
        for record in records:
            if "provider" in record:
                meter = result[record["provider"]]
            for call in record.get("calls", []):
                if call["resolved_model"] != meter.model or call["status"] not in ("ok", "output_limit"):
                    raise ValueError("unaccounted prior call")
                amount = Decimal(call["usd"])
                if not amount.is_finite() or amount < 0:
                    raise ValueError("invalid charge")
                ledger[meter.vendor] = ledger.get(meter.vendor, Decimal(0)) + amount
                meter.max_calls -= 1
    return result


@contextmanager
def lab():
    with pilot.database(sales_employee=True) as (admin, _, pg):
        from axon.test_deal_evidence import pipeline
        clock = pilot.DialogueClock()
        with patch("django.utils.timezone.now", new=clock):
            clock.advance(7 * 86400)
            if publish(admin) != PROFILES:
                raise RuntimeError("Unexpected pilot profiles")
            cfg = json.loads((ROOT / "outputs/pilot/profile51-family.json").read_bytes())
            cfg["assistant"]["questions"]["children_ages"] = "Подскажите, пожалуйста, сколько лет ребёнку?"
            sport = admin.get(pilot.BASE + "/profiles/sport").json()["config"]
            locales = json.loads((ROOT / "outputs/pilot/locale-057.json").read_bytes())
            for profile, config in (("hotel",cfg),("sport",sport)):
                config["pipeline"] = pipeline([])
                for key, translations in locales[profile].items():
                    config["catalog"][key]["translations"] = translations
                _publish(admin, profile, config)
            os.environ.update(AXON_AFTERCARE_ORGS=os.environ["AXON_MODEL_ORGS"],
                              AXON_OPENAI_API_KEY="pilot-only")
            yield admin, clock, dict(postgres=pg, clock=clock().isoformat(), code=pilot.code_hash(),
                              hotel=pilot.digest(cfg), sport=pilot.digest(sport),
                              lab={name: pilot.file_hash(Path(__file__).with_name(name))
                                   for name in ("manual54.py", "receipt55.py", "manual61.py", "protocol74.py")})


def _publish(admin, profile, config):
    url = pilot.BASE + "/profiles/" + profile
    rev = admin.get(url).json()["revision"]
    pilot.post(admin, url, dict(action="save", revision=rev, config=config))
    pilot.post(admin, url, dict(action="publish", revision=rev + 1))
    if admin.get(url).json()["config"] != config:
        raise RuntimeError("Profile publication failed")


def chat(provider, meter, profile, start, log, admin, clock, *, extended=False):
    url = pilot.BASE + "/profiles/" + profile
    base = admin.get(url).json()["config"]
    try:
        with ExitStack() as stack:
            if extended:
                clock = pilot.DialogueClock()
                stack.enter_context(patch("django.utils.timezone.now", new=clock))
                stack.enter_context(patch("django.core.signing.time", SimpleNamespace(time=lambda: clock().timestamp())))
                clock.advance(7 * 86400)
            _dialog(provider, meter, profile, start, log, admin, clock, faults=stack if extended else None)
    finally:
        if base != admin.get(url).json()["config"]:
            _publish(admin, profile, base)


def _local_history(opened):
    """Synthetic starting state for one manual reference, with no scripted messages or API calls."""
    from django.db import transaction
    from django.utils import timezone
    from axon.channels.http import scope
    from axon.models import Case
    from axon.extensions.sales_flow import SalesTurn
    from axon.extensions import comparisons

    with transaction.atomic():
        tenant = scope("nomad-lab")
        case = Case.objects.select_for_update().get(tenant=tenant, conversation_id=opened["id"],
                                                   pk=opened["case_id"])
        turn = SalesTurn(case.conversation, None, case=case)
        turn.state = turn.restore()
        turn.now = timezone.now()
        turn.customer = turn.chat.customer
        current = comparisons._snapshot(turn)
        record = {}
        totals = [current["total"]]
        for ages in ("none", FAMILY["children_ages"]):
            values = dict(adults=FAMILY["adults"], rooms=FAMILY["rooms"], children_ages=ages)
            _, item, key = comparisons._calculate(turn, current, values, 3, None, "ru")
            record = comparisons.history_entry(record, None, values, 3, key)
            totals.append(item["total"])
        case.focus[comparisons.KEY] = dict(record, anchor=comparisons._anchor(turn))
        case.focus["outside_chat"] = "ru"
        case.save(update_fields=["focus"])
        return totals


def _dialog(provider, meter, profile, start, log, admin, clock, *, faults=None):
    from django.test import Client
    from axon.test_api import command
    from axon.test_model_transport import response
    from django.utils import timezone

    client = Client(HTTP_HOST="localhost", enforce_csrf_checks=faults is not None)
    opening = dict(profile=profile)
    offline = None
    if faults is not None:
        client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/csrf").json()["csrf"]
        opening.update(opening_key=token_hex(32), remember_draft=True)
    opened = pilot.post(client, pilot.BASE + "/chats", opening)
    client.defaults["HTTP_X_CHAT_TOKEN"] = opened["token"]
    url = pilot.BASE + "/chats/" + opened["id"]
    if meter:
        meter.begin_dialogue()
    os.environ["AXON_OPENAI_MODEL"] = meter.model if meter else "offline"
    initial = None
    if start in ("quote", "history"):
        fields = FAMILY if profile == "hotel" else CLASS
        pilot.post(client, url, command("quote", fields=fields))
        initial = client.get(url).json()["offer"]
    displayed = choice = None
    private = {opened["id"], opened["token"], opened["case_id"]}
    if faults is not None:
        private.add(opening["opening_key"])
    log(dict(provider=provider, profile=profile, start=start, **observe(opened),
             original=initial and initial["total"], model=meter and meter.model))
    if start == "history":
        log(dict(seed="synthetic_local_options_after_privacy", totals=_local_history(opened)))

    def send(body, placeholder):
        if meter:
            from stage49 import CONTACT
            if any(v.encode() in body for v in private | {CONTACT}):
                raise ValueError("private data in test request")
            result = meter.request(body, placeholder)
            try:
                decision = pilot.openai_provider._answer(result, ("intent", "changes", "ask"), optional=("voice",))
                item = {k: decision[k] for k in ("intent", "ask")}
                if decision["intent"] in ("update", "initial", "continuation", "quantity", "restated"):
                    # Record citation offsets only, never proposed private values.
                    item["spans"] = [[text.find(c["evidence"]), len(c["evidence"])]
                                     for c in decision["changes"] if isinstance(c, dict)
                                     and isinstance(c.get("evidence"), str) and c["evidence"] in text]
                if decision["intent"] in ("number", "members"):
                    # Synthetic counts and offsets only. Never log generated free text.
                    item["proof"] = [
                        dict(value=c["value"], start=text.find(c["evidence"]), length=len(c["evidence"]))
                        for c in decision["changes"] if isinstance(c, dict)
                        and type(c.get("value")) is int and 0 <= c["value"] < 1000
                        and isinstance(c.get("evidence"), str)]
                if decision["intent"] == "quantity":
                    item["roles"] = [c["field"] for c in decision["changes"] if isinstance(c, dict)
                                     and c.get("field") in ("total", "increase", "decrease")]
                if decision["intent"] == "description" and type(decision["changes"]) is dict:
                    attributes = json.loads(json.loads(body)["input"]).get("attributes", {})
                    item["changes"] = [
                        dict(field=k, value=c["value"], evidence=c["evidence"])
                        for k, c in decision["changes"].items()
                        if k in attributes and isinstance(c, dict) and isinstance(c.get("evidence"), str)
                        and c["evidence"] in text and isinstance(c.get("value"), str)
                        and (c["value"] == "none" or c["value"].isdigit() and len(c["value"]) <= 3)]
                if decision["intent"] in ("compare_ru", "compare_ky", "compare_en", "position", "reference"):
                    data = json.loads(json.loads(body)["input"])
                    allowed = ["position"] if "positions" in data else data.get("comparison", {}).get("fields", [])
                    if set(data) == {"text"}:
                        allowed = ["reference"]
                    # Distinguish omissions from unrecognized, redacted changes.
                    item["change_count"] = len(decision["changes"])
                    item["changes"] = [c for c in decision["changes"]
                                       if isinstance(c, dict) and c.get("field") in allowed
                                       and isinstance(c.get("evidence"), str) and c["evidence"] in text
                                       and isinstance(c.get("value"), str) and len(c["value"]) <= 24]
                readings.append(item)
            except (ValueError, TypeError, KeyError):
                readings.append({"invalid": True})
            return result
        packet = json.loads(body)
        data = json.loads(packet["input"])
        print("Offline reading", len(readings) + 1, json.dumps(data.get("comparison"), ensure_ascii=False))
        # A human reviewer may consult the exact prompt and schema locally.
        (ROOT / "output/manual54-request.json").write_text(
            json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf8")
        while True:
            try:
                item = json.loads(input("reading JSON> "))
            except ValueError:
                continue
            if isinstance(item, dict):
                readings.append(item)
                return response(item)

    turn = 0
    while True:
        if meter and (meter.stop or meter.timed_out or meter.output_limited):
            log(dict(stop=meter.stop or "dialogue limit"))
            return
        text = input("client (/resume, /prepare, /review, /submit, /handoff, /pause, /change, /reopen, /stale, /back)> ").strip()
        if text == "/handoff":
            from receipt55 import receive
            if any(observe(opened).values()):
                raise RuntimeError("chat-only lab requires no submissions")
            event = command("handoff", case_id=opened["case_id"])
            sent = pilot.post(client, url, event)
            if sent["mode"] != "waiting" or not pilot.post(client, url, event)["duplicate"]:
                raise RuntimeError("handoff failed")
            log(dict(action=text, mode=sent["mode"], duplicate=True, **observe(opened)))
            receive(client, opened, None, log)
            return
        if text == "/back":
            return
        if faults is not None and text in ("/offline", "/online"):
            if text == "/offline" and offline is None:
                offline = faults.enter_context(ExitStack())
                offline.enter_context(patch("axon.extensions.sales.options", return_value=({}, "source_unavailable")))
            elif text == "/online" and offline is not None:
                offline.close()
                offline = None
            log(dict(action=text, source_unavailable=offline is not None))
            continue
        if faults is not None and text == "/pause48":
            clock.advance(172800)
            expired = client.get(url).status_code
            if expired != 403:
                raise RuntimeError("old guest token still valid")
            fresh = pilot.post(client, url + "/draft-access", dict(action="resume", opening_key=opening["opening_key"]))
            client.defaults["HTTP_X_CHAT_TOKEN"] = fresh["token"]
            private.add(fresh["token"])
            state = client.get(url)
            if state.status_code != 200 or state.json().get("choice_id") or state.json().get("offer"):
                raise RuntimeError("draft recovery failed")
            stale = None
            if choice:
                event = command("quote", case_id=opened["case_id"], choice_id=choice)
                stale = client.post(url, event, content_type="application/json").status_code
                if stale != 409:
                    raise RuntimeError("stale choice")
            choice = displayed = None
            log(dict(action=text, at=timezone.now().isoformat(), seconds=172800, expired_status=expired,
                     recovered=True, old_choice_status=stale, **observe(opened)))
            continue
        if text == "/resume":
            # Simulate a lost HTTP response. Recover the opaque pointer from GET only.
            displayed = None
            state = client.get(url).json()
            choice = state.get("choice_id")
            log(dict(action=text, can_prepare=bool(choice), review_required=state.get("review_required", False),
                     review_action=state.get("review_action"), **observe(opened)))
            continue
        if text in ("/prepare", "/review"):
            displayed = None
            if text == "/prepare":
                if not choice:
                    log(dict(action="blocked", reason="no_current_choice"))
                    continue
                event = command("quote", case_id=opened["case_id"], choice_id=choice)
                choice = None
                response = client.post(url, event, content_type="application/json")
                if response.status_code == 409:
                    log(dict(action="blocked", reason="choice_expired", **observe(opened)))
                    continue
                if response.status_code != 200 or not pilot.post(client, url, event).get("duplicate"):
                    raise RuntimeError("review failed")
            state = client.get(url).json()
            offer = state["offer"]
            if text == "/review" and offer:
                displayed = offer
            log(dict(action=text, fields={k:v for k,v in state["fields"].items() if k != "contact"},
                     total=offer and offer["total"], calculation=offer and offer["calculation"],
                     rate=offer and offer["rate_id"], currency=offer and offer["currency"],
                     replacement=bool(offer and initial and offer["id"] != initial["id"]),
                     review_action=state.get("review_action"),
                     **observe(opened)))
            continue
        if text == "/reopen" and profile != "sport":
            continue
        if text in ("/pause", "/change", "/reopen", "/stale") and (initial or (faults and text != "/stale")):
            info = {}
            if text == "/pause":
                clock.advance(2400)
                info["seconds"] = 2400
            elif text in ("/change", "/reopen"):
                cfg = admin.get(pilot.BASE + "/profiles/" + profile).json()["config"]
                if profile == "hotel":
                    cfg["catalog"]["rate-a"]["nightly"] = "5600.00"
                    cfg["catalog"]["family-test"]["nightly"] = "7200.00"
                else:
                    cfg["catalog"]["yoga-class"].update(stock=4 if text == "/reopen" else 3, unit="550.00")
                _publish(admin, profile, cfg)
                info["digest"] = pilot.digest(cfg)
            elif (client.get(url).json()["offer"] or {}).get("id") != initial["id"]:
                from stage49 import CONTACT
                event = command("accept", case_id=opened["case_id"], offer_id=initial["id"], fields={"contact": CONTACT})
                info["status"] = client.post(url, event, content_type="application/json").status_code
                if info["status"] != 409:
                    raise RuntimeError("stale acceptance")
            state = client.get(url).json()
            displayed = None
            log(dict(action=text, at=timezone.now().isoformat(), **info, **observe(opened),
                     stage=state["stage"], offer=state["offer"] and state["offer"]["total"]))
            continue
        if text.startswith("/") and text != "/submit":
            continue
        if text == "/submit":
            result = confirm(client, admin, opened, displayed)
            log(result)
            if result["action"] == "accept":
                from receipt55 import receive
                if receive(client, opened, displayed, log) == "/after":
                    from manual61 import after

                    def model_call(line, event):
                        nonlocal text, readings
                        text, readings = line, []
                        with patch.object(pilot.openai_provider, "_post", new=send):
                            result = client.post(url, event, content_type="application/json")
                        return result, readings

                    private.add(displayed["id"])
                    after(client, admin, opened, private, model_call, meter, clock, turn, log, displayed)
                return
            continue
        if not text:
            continue
        readings = []
        cursor = len(meter.calls) if meter else 0
        started = monotonic()
        turn += 1
        event = command("message", text=text)
        started_at = timezone.now().isoformat()
        try:
            with patch.object(pilot.openai_provider, "_post", new=send):
                reply = pilot.post(client, url, event)
        except BaseException:
            log(dict(turn=turn, error="interrupted", calls=meter.calls[cursor:] if meter else []))
            raise
        elapsed = round(1000 * (monotonic() - started))
        if reply.get("new_chat_required"):
            with patch.object(pilot.openai_provider, "_post", side_effect=AssertionError("replayed model call")):
                copy = pilot.post(client, url, event)
                old = client.get(url)
                denied = client.post(url + "/draft-access", dict(action="resume", opening_key=opening["opening_key"]),
                                     content_type="application/json")
            if not copy.get("duplicate") or old.status_code != 403 or denied.status_code != 403:
                raise RuntimeError("old web access")
            log(dict(turn=turn, at=started_at, text=text, reply=reply["reply"], mode=reply["mode"], duplicate=True,
                     elapsed_ms=elapsed, calls=meter.calls[cursor:], readings=readings, new_chat_required=True,
                     read_status=old.status_code, resume_status=denied.status_code, **observe(opened,event["event_id"])))
            return
        state = client.get(url).json()
        # Repeat the HTTP event, not the customer's utterance. No additional
        # model calls, new messages, or silent changes to the visible state.
        with patch.object(pilot.openai_provider, "_post", side_effect=AssertionError("replayed model call")) as api:
            replay = pilot.post(client, url, event)
        if not replay.get("duplicate") or api.called or client.get(url).json() != state:
            raise RuntimeError("message replay mismatch")
        displayed = None
        offer = state.get("offer")
        choice = reply.get("choice_id")
        if choice:
            private.add(choice)
        if not initial and offer:
            initial = offer
        log(dict(turn=turn, at=started_at, text=text, reply=reply.get("reply"), notice=reply.get("queue_notice"),
                 mode=reply["mode"], stage=reply["stage"], duplicate=True,
                 offer=offer and offer["total"], same_offer=offer == initial if initial else None,
                 can_prepare=bool(choice), review_required=state.get("review_required", False),
                 actions=reply.get("available_actions", []), review_action=reply.get("review_action"),
                 fields={k:v for k,v in state["fields"].items() if k != "contact"},
                 rate=offer and offer["rate_id"], **observe(opened,event["event_id"]),
                 elapsed_ms=elapsed if meter else None, calls=meter.calls[cursor:] if meter else [],
                 readings=readings))
        if reply["mode"] == "waiting" and not any(observe(opened).values()):
            from receipt55 import receive
            receive(client, opened, None, log)
        if reply["mode"] != "auto":
            return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        raise SystemExit("Interactive terminal required.")
    experiment = os.environ.get("AXON_MANUAL_SERIES") == "74"
    extended = os.environ.get("AXON_MANUAL_SERIES") in ("76", "77")
    meters = providers(args.live)
    path = ROOT / "output" / ("manual55-" + uuid4().hex[:12] + ".jsonl")
    path.parent.mkdir(exist_ok=True)
    print("Synthetic data only. Local transcript:", path.name, flush=True)
    with lab() as (admin, clock, meta), path.open("x", encoding="utf8") as stream:
        def log(row):
            line = json.dumps(row, ensure_ascii=False)
            print(line, file=stream, flush=True)
            print(json.dumps({k:v for k,v in row.items() if k not in ("calls","lab","profiles","at","rates")},
                             ensure_ascii=False), flush=True)
        log(dict(meta, live=args.live, rates={p: pilot.RATES[p] for p in meters if args.live},
                 remaining={p:[m.max_calls, str(m.budget - m.ledger.get(m.vendor, Decimal(0)))]
                            for p,m in meters.items() if m}))
        try:
            while True:
                choice = input(f"{'/'.join(meters)} hotel/sport quote/empty or hotel history (/quit)> ").split()
                if experiment and choice != ["/quit"]:
                    if len(choice) != 4 or choice[3] not in ("A", "B") or choice[2] != "empty":
                        print("For series 74 specify provider, profile, empty and A or B")
                        continue
                    arm = choice.pop()
                if choice == ["/quit"]:
                    break
                if (len(choice) == 3 and choice[0] in meters and choice[1] in ("hotel", "sport")
                        and (choice[2] in ("quote", "empty") or choice[1:] == ["hotel", "history"])):
                    if experiment:
                        from protocol74 import protocol

                        def tagged(row):
                            log(dict(row, arm=arm))

                        with protocol(arm):
                            chat(choice[0], meters[choice[0]], *choice[1:], tagged, admin, clock)
                    else:
                        chat(choice[0], meters[choice[0]], *choice[1:], log, admin, clock, extended=extended)
        finally:
            log(dict(end=pilot.code_hash(), stop={p:m.stop for p,m in meters.items() if m},
                     end_lab={name: pilot.file_hash(Path(__file__).with_name(name)) for name in meta["lab"]}))


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        pass
