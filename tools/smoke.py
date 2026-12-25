"""Exercise a temporary local AXON demo over HTTP. Creates a synthetic hotel request."""
import argparse
import hmac
import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import (
    HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request, build_opener,
)
from uuid import UUID, uuid4


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


class Browser:
    def __init__(self, port):
        self.origin = f"http://127.0.0.1:{port}"
        self.http = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(CookieJar()))
        self.csrf = self.send("csrf", "/api/csrf")["csrf"]

    def send(self, step, path, payload=None, token=None):
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            headers.update({"Content-Type": "application/json", "Origin": self.origin,
                            "X-CSRFToken": self.csrf})
        if token is not None:
            headers["X-Chat-Token"] = token
        request = Request(self.origin + path, data=data, headers=headers)
        try:
            with self.http.open(request, timeout=10) as response:
                require(response.headers.get_content_type() == "application/json",
                        f"{step}: expected JSON")
                result = json.load(response, parse_float=Decimal)
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f"{step}: HTTP {exc.code}") from None
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"{step}: {type(exc).__name__}") from None
        require(isinstance(result, dict), f"{step}: expected a JSON object")
        return result


def itinerary(today):
    if date(2026, 11, 1) <= today <= date(2026, 12, 31):
        return date(2026, 12, 31), "ny-package", Decimal("20000.00")
    arrival = today + timedelta(days=7)
    # Keep the two regular nights outside synthetic campaigns and the closed night.
    for start, end in [(date(2026, 12, 31), date(2027, 1, 4)),
                       (date(2027, 1, 30), date(2027, 2, 2)),
                       (date(2027, 3, 15), date(2027, 3, 16))]:
        if arrival < end and arrival + timedelta(days=2) > start:
            arrival = end
    return arrival, "rate-a", Decimal("10000.00")


def run(port=8000, *, test_pipeline=False):
    require(type(port) is int and 0 < port < 65536, "Invalid local port")
    password = os.getenv("AXON_DEMO_PASSWORD")
    require(password, "Set AXON_DEMO_PASSWORD for the temporary demo account")
    staff = Browser(port)
    login = staff.send("login", "/api/login", {"username": "demo", "password": password})
    staff.csrf = login["csrf"]
    require(staff.csrf, "Missing CSRF token after login")

    # Keep the public flow independent of the employee's authenticated cookies.
    guest = Browser(port)
    base = "/api/nomad-lab"
    if test_pipeline:
        # Only tools/local.py supplies this switch on a brand new disposable DB.
        url = base + "/profiles/hotel"
        draft = staff.send("draft", url)
        graph = Path(__file__).resolve().parents[1] / "axon/examples/pipeline.json"
        draft["config"]["pipeline"] = json.loads(graph.read_text(encoding="utf-8"))
        saved = staff.send("pipeline", url, dict(action="save", config=draft["config"], revision=draft["revision"]))
        staff.send("publish", url, dict(action="publish", revision=saved["revision"]))
    general = guest.send("intake", base + "/chats", {"profile": "general"})
    intake = base + "/chats/" + str(UUID(general["id"]))
    def send(action, **data):
        return guest.send(action, intake, dict(event_id=str(uuid4()), action=action, **data), general["token"])
    first = send("message", text="Тема: Доставка; Перезвонить: да")
    require(first["missing"] == ["phone"], "Expected private input")
    changed = send("message", text="Исправьте Перезвонить на нет")
    require(changed["stage"] == "review" and changed["fields"]["subject"] == "Доставка",
            "Correction failed")
    submitted = send("submit", revision=changed["revision"])
    require(submitted["stage"] == "submitted" and submitted["submission"], "Submission failed")
    print("General intake HTTP OK: correction, review, submission")
    opening = {"profile": "hotel", "opening_key": secrets.token_hex(32)}
    chat = guest.send("chat", base + "/chats", opening)
    replay = guest.send("opening replay", base + "/chats", opening)
    require(replay == {**chat, "duplicate": True}, "Opening replay did not restore the same session")
    print("Web opening HTTP OK: one chat, case and guest token after retry")
    chat_id = str(UUID(chat["id"]))
    path = base + "/chats/" + chat_id
    token = chat["token"]
    require(token, "Missing chat token")

    today = datetime.now(timezone(timedelta(hours=6))).date()  # Bishkek, demo fixture
    arrival, rate, total = itinerary(today)
    quote = guest.send("quote", path, {
        "action": "quote", "event_id": str(uuid4()),
        "fields": {"adults": 2, "children_ages": "none", "rooms": 1, "category": "Twin",
                   "check_in": arrival.isoformat(), "check_out": (arrival + timedelta(days=2)).isoformat()},
    }, token)
    require(quote.get("stage") == "offered", "Quote did not reach offered")
    offer = quote["offer"]
    require(offer["rate_id"] == rate and Decimal(offer["total"]) == total, "Wrong rate or total")

    accept = {"action": "accept", "event_id": str(uuid4()), "offer_id": str(UUID(offer["id"])),
              "fields": {"contact": "axon-smoke@example.invalid"}}
    for repeat in (False, True):
        step = "repeat" if repeat else "accept"
        reply = guest.send(step, path, accept, token)
        require(reply.get("stage") == "requested" and reply.get("mode") == "auto",
                f"{step}: wrong stage or mode")
        require(reply.get("duplicate", False) is repeat, f"{step}: wrong duplicate flag")

    cases = staff.send("cases", base + "/cases")["cases"]
    matches = [case for case in cases if case["chat_id"] == chat_id]
    require(len(matches) == 1 and matches[0]["stage"] == "requested" and matches[0]["id"],
            "Expected exactly one submitted case for this chat")
    print(f"HTTP smoke OK: {rate}, {total} KGS, duplicate recognized, one CRM case")

    # The non-owner DB role must preserve the old case, including its receipt,
    # when the same guest makes a second request in this conversation.
    new = {"action": "new_case", "event_id": str(uuid4())}
    second = guest.send("split", path, new, token)
    require(second["case_number"] == 2 and second["fields"] == {}, "New request inherited state")
    retry = guest.send("split retry", path, new, token)
    require(retry["duplicate"] and retry["case_id"] == second["case_id"], "Case creation replay failed")
    require(guest.send("old retry", path, accept, token)["duplicate"], "Lost original receipt")
    overview = guest.send("choose", path, token=token)
    require(overview["selection_required"] and len(overview["cases"]) == 2, "Missing selection")
    guest.send("other request", path, dict(action="quote", event_id=str(uuid4()),
               case_id=second["case_id"], fields={"adults": 1}), token)
    original = staff.send("original", path + "?case_id=" + chat["case_id"])
    other = staff.send("second", path + "?case_id=" + second["case_id"])
    require(original["fields"]["adults"] == 2 and len(original["operations"]) == 1
            and other["fields"] == {"adults": 1} and not other["operations"], "Scope mismatch")
    customer = staff.send("customer", base + "/customers/" + original["customer"])
    require(len(customer["chats"]) == 1 and {c["case_id"] for c in customer["cases"]} ==
            {chat["case_id"], second["case_id"]}, "Customer history mismatch")
    print("Parallel requests HTTP OK: one customer, one chat, two cases, one operation")
    if test_pipeline:
        deal = base + "/cases/" + chat["case_id"] + "/deal"
        start = staff.send("deal", deal)
        require(start["stage"] == "lead" and start["submission_verified"], "Missing accepted request")
        for destination in ("review", "processed"):
            update = dict(event_id=str(uuid4()), to=destination, expected_revision=start["revision"],
                          expected_case_revision=original["revision"])
            start = staff.send(destination, deal, update)
            require(start["stage"] == destination, "Unexpected deal transition")
        retry = staff.send("repeat decision", deal, update)
        require(retry["duplicate"] and len(retry["history"]) == 2, "Repeated transition")
        selected = staff.send("filter deals", base + "/cases?deal_stage=processed&profile=hotel")["cases"]
        require([row["id"] for row in selected] == [chat["case_id"]], "Deal filter crossed cases")
        require(staff.send("sibling", base + "/cases/" + second["case_id"] + "/deal")["stage"] == "lead",
                "Sibling inherited decision")
        print("Deal HTTP OK: published graph, registered request, independent stages, retry, filter")


def run_guest_choice(staff, url, callback, event, headers, prefix, key, path, chat):
    """Exercise the general profile under the restricted application role, with fake transport."""
    import re
    import time
    from unittest.mock import patch
    from axon.channels.worker import deliver_one, process_one

    def submit(**message):
        event["message"].update(message, date=int(time.time()))
        req = Request(staff.origin + callback, data=json.dumps(event).encode(), headers=headers)
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=10) as response:
            require(response.status == 200, "Guest input rejected")

    staff.send("allow choices", url, {"enabled": True, "guest_choices": True})
    with patch("axon.channels.transport.send", side_effect=["31", "32", "33"]) as send, patch.dict(
            os.environ, {prefix + "ALLOW_SEND": "1", prefix + "TOKEN": "synthetic-only"}):
        for _ in range(2):
            require(deliver_one("nomad-lab", key), "Missing prior reply")
        submit(message_id=34, text="Перезвонить: нет")
        require(process_one("nomad-lab", key), "No selection offered")
        require(deliver_one("nomad-lab", key), "No prompt dispatched")
        prompt = send.call_args.kwargs["text"]
        codes = re.findall(r"AX-[A-Z2-9]{6}", prompt)
        require(len(codes) == 2 and send.call_count == 3, "Invalid prompt")
        time.sleep(1)  # Telegram timestamps are whole seconds, receipts have microseconds.
        submit(message_id=35, text=codes[1], reply_to_message={"message_id": 33, "text": prompt,
                                                               "from": {"id": 101, "is_bot": True}})
        require(process_one("nomad-lab", key) and not process_one("nomad-lab", key), "Guest routing failed")
    choice, = staff.send("control", url + "/inbox?state=control")["events"]
    require(not choice["body"] and not choice["refs"] and not choice["case_id"], "Control leaked")
    changed = staff.send("picked case", path + chat["case_id"])
    require(changed["stage"] == "review" and changed["fields"]["subject"] == "Обучение"
            and len(changed["channel_inputs"]) == 2, "Guest selection mixed cases")
    print("Guest choice HTTP OK: general profile, restricted role, private reply, original text only")
    return changed


def run_group_review(staff, url, callback, headers, key):
    """No outbound credentials. Exercise grouping, admin visibility and handoff with RLS."""
    import time
    from axon.channels.worker import process_one

    def incoming(number, text, sender=99):
        msg = {"message_id": number, "text": text, "date": int(time.time()), "from": {"id": sender, "is_bot": False},
               "chat": {"id": sender, "type": "private"}}
        req = Request(staff.origin + callback, data=json.dumps({"message": msg}).encode(), headers=headers)
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=10) as response:
            require(response.status == 200, "Group input rejected")

    staff.send("collect", url, {"enabled": True, "collect_seconds": 1})
    incoming(1, "Тема: Встреча", sender=98)
    incoming(2, "Перезвонить: нет", sender=98)
    time.sleep(1.05)
    require(process_one("nomad-lab", key) and not process_one("nomad-lab", key), "Expected one turn")
    parts = staff.send("group inbox", url + "/inbox?state=done")["events"][:2]
    require(parts[0]["group_head_id"] == parts[1]["id"], "Missing group")
    path = "/api/nomad-lab/chats/" + parts[0]["thread__conversation_id"]
    chat = staff.send("group detail", path)
    require(chat["fields"]["subject"] == "Встреча" and chat["stage"] == "review"
            and len(chat["channel_inputs"]) == 2, "Dropped a fragment")
    require(chat["mode"] == "waiting", "No secure-form handoff")
    staff.send("end collection", url, {"enabled": True, "collect_seconds": 0})
    incoming(1, "Тема: Вопрос")
    require(process_one("nomad-lab", key), "Missing independent turn")
    row = staff.send("independent inbox", url + "/inbox?state=done")["events"][0]
    chat = staff.send("independent peer", "/api/nomad-lab/chats/" + row["thread__conversation_id"])
    sibling = staff.send("new case", url + "/threads/" + row["thread_id"] + "/cases", {
        "event_id": str(uuid4()), "reason": "Вторая тема", "expected_seq": chat["channel"]["last_seq"],
        "expected_cases": 1})
    incoming(3, "Завтра")
    require(process_one("nomad-lab", key), "Missing review")
    incoming(4, "Хочу поговорить с сотрудником")
    group, = staff.send("review", url + "/review")["groups"]
    require(group["pending_count"] == 1 and group["input"]["body"] == "Завтра", "Missing follow-up")
    decision = dict(event_id=str(uuid4()), reason="Просьба клиента", case_id=sibling["case_id"],
                    expected_seq=group["expected_seq"], expected_queue=group["expected_queue"])
    target = url + "/inbox/" + group["input"]["id"] + "/handoff"
    require(staff.send("transfer review", target, decision)["mode"] == "waiting"
            and staff.send("repeat transfer", target, decision)["duplicate"], "Duplicate handoff")
    print("Grouped messages HTTP OK: general profile, 2 inputs, 1 turn, review queue and idempotent handoff")


def run_channels(port):
    """Only called inside the in-process disposable WSGI lab with no outbound keys."""
    from axon.channels.worker import process_one
    from django.db import connections
    staff = Browser(port)
    staff.csrf = staff.send("login", "/api/login", {
        "username": "demo", "password": os.environ["AXON_DEMO_PASSWORD"]})["csrf"]
    run_knowledge(port, staff)
    base = "/api/nomad-lab/channels"
    now = int(datetime.now(timezone.utc).timestamp())
    samples = {
        "telegram": {"update_id": 73, "message": {"message_id": 22, "date": now,
                     "from": {"id": 77, "is_bot": False}, "chat": {"id": 77, "type": "private"},
                     "text": "Тема: Поддержка"}},
        "whatsapp": {"object": "whatsapp_business_account", "entry": [{"changes": [
            {"field": "messages", "value": {"messaging_product": "whatsapp",
             "metadata": {"phone_number_id": "101"}, "messages": [
                 {"id": "wamid.test", "from": "77", "timestamp": str(now),
                  "type": "text", "text": {"body": "Тема: Поддержка"}}]}}]}]},
        "instagram": {"object": "instagram", "entry": [{"id": "101", "messaging": [{
            "sender": {"id": "77"}, "recipient": {"id": "101"}, "timestamp": now*1000,
            "message": {"mid": "mid.test", "text": "Можно подробнее?",
                        "reply_to": {"story": {"id": "321"}}}}]}]},
    }
    ids = set()
    for name, event in samples.items():
        row = staff.send("register", base, {"profile": "general", "provider": name, "account": "101"})
        key = UUID(row["id"])
        secret = secrets.token_urlsafe(32)
        prefix = "AXON_CHANNEL_" + key.hex.upper() + "_"
        os.environ[prefix + "SECRET"] = secret
        os.environ[prefix + "VERIFY"] = secrets.token_urlsafe(32)
        url = base + "/" + str(key)
        staff.send("enable", url, {"enabled": True})
        if name == "instagram":
            staff.send("source", url + "/sources", {
                "kind": "story", "key": "321", "summary": "Экскурсия", "expires_at": None})
        data = json.dumps(event).encode()
        headers = {"Content-Type": "application/json"}
        if name == "telegram":
            headers["X-Telegram-Bot-Api-Secret-Token"] = secret
        else:
            headers["X-Hub-Signature-256"] = "sha256=" + hmac.digest(secret.encode(), data, "sha256").hex()
        for _ in range(2):
            req = Request(staff.origin + row["callback"], data=data, headers=headers)
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=10) as response:
                require(response.status == 200, "Webhook rejected")
        require(process_one("nomad-lab", key) and not process_one("nomad-lab", key), "Duplicate turn")
        inbox = staff.send("inbox", url + "/inbox")["events"]
        require(len(inbox) == 1 and inbox[0]["state"] == "done", "Unexpected inbox")
        chat_id = inbox[0]["thread__conversation_id"]
        ids.add(chat_id)
        chat = staff.send("chat detail", "/api/nomad-lab/chats/" + chat_id)
        if name == "instagram":
            require("Экскурсия" in chat["messages"][-1]["body"], "Story binding failed")
        else:
            require(chat["fields"] == {"subject": "Поддержка"}, "Lost field")
        if name == "telegram":
            thread = chat["channel"]
            extra = staff.send("channel case", url + "/threads/" + thread["thread_id"] + "/cases", {
                "event_id": str(uuid4()), "reason": "Ещё одна заявка", "expected_seq": thread["last_seq"],
                "expected_cases": 1})
            event["message"].update(message_id=24, text="Тема: Обучение")
            req = Request(staff.origin + row["callback"], data=json.dumps(event).encode(), headers=headers)
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=10) as response:
                require(response.status == 200, "Second input rejected")
            require(process_one("nomad-lab", key) and not process_one("nomad-lab", key), "Review not parked")
            pending, = staff.send("ambiguous", url + "/inbox?state=review")["events"]
            route = url + "/inbox/" + pending["id"] + "/route"
            assignment = dict(event_id=str(uuid4()), reason="Тема подтверждена", case_id=extra["case_id"],
                              expected_seq=thread["last_seq"])
            staff.send("route", route, assignment)
            require(process_one("nomad-lab", key), "Missing routed input")
            require(staff.send("retry route", route, assignment)["duplicate"], "Lost assignment receipt")
            path = "/api/nomad-lab/chats/" + chat_id + "?case_id="
            original = staff.send("first case", path + chat["case_id"])
            chat = staff.send("second case", path + extra["case_id"])
            require(chat["fields"] == {"subject": "Обучение"} and original["fields"] == {"subject": "Поддержка"}
                    and len(chat["channel_inputs"]) == len(original["channel_inputs"]) == 1, "Mixed histories")
            print("Routing HTTP OK: ambiguous turn parked, assigned, replayed and separated")
            chat = run_guest_choice(staff, url, row["callback"], event, headers, prefix, key, path, chat)
        closed = staff.send("close", "/api/nomad-lab/chats/" + chat_id, {
            "action": "close", "event_id": str(uuid4()), "expected_seq": chat["messages"][-1]["seq"]})
        require(closed["closed_at"], "Missing closure")
        if name == "telegram":
            run_group_review(staff, url, row["callback"], headers, key)
    require(len(ids) == 3, "Channels were merged")
    connections.close_all()
    print("Signed HTTP callbacks OK: 3 isolated peers, story context, duplicates suppressed")


def run_knowledge(port, staff):
    base = "/api/nomad-lab"
    url = base + "/profiles/hotel/knowledge"
    items = [{"key": "directions", "questions": ["Где вход?"], "answer": "Вход со двора.",
              "source": "Synthetic map", "valid_from": "2025-01-01", "valid_until": "2099-12-31"}]
    preview = staff.send("preview", url, {"action": "preview", "entries": items, "questions": ["Где вход?"]})
    live = staff.send("publication", url, {"action": "publish", "entries": items, "revision": 0})
    require(live["digest"] == preview["digest"], "Changed publication")
    before = staff.send("before", base + "/cases")["cases"]
    profile = base + "/profiles/hotel"
    draft = staff.send("draft", profile)
    trial = staff.send("try", profile, {"action": "test_chat", "revision": draft["revision"],
        "messages": ["двое взрослых", "Где вход?", "Дайте оператора", "согласен"]})
    require(trial["steps"][1]["reply"] == items[0]["answer"] and trial["skipped"] == 1,
            "Draft simulation failed")
    require(before == staff.send("after", base + "/cases")["cases"], "Leaked simulation")
    guest = Browser(port)
    chat = guest.send("chat", base + "/chats", {"profile": "hotel"})
    path = base + "/chats/" + chat["id"]
    def ask(text):
        return guest.send("dialogue", path, {"action": "message", "event_id": str(uuid4()), "text": text},
                          chat["token"])
    question = "Сколько стоит с 10 по 12 февраля для двоих взрослых, один номер, без детей?"
    require("год" in ask(question)["reply"], "Expected explicit year")
    require(ask("Где вход?")["reply"] == items[0]["answer"], "Lost knowledge entry")
    facts = {"adults": 2, "rooms": 1, "children_ages": "none"}
    require(guest.send("memory", path, token=chat["token"])["fields"] == facts, "Lost intake")
    year = str(date.today().year + 1)
    ask(year)
    facts.update(check_in=year + "-02-10", check_out=year + "-02-12")
    require(guest.send("memory", path, token=chat["token"])["fields"] == facts, "Lost provisional range")
    print("Knowledge HTTP OK: preview, publication, compound question, interruption, explicit year, retained facts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    try:
        run(parser.parse_args().port)
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
