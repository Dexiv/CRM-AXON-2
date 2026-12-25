"""Fill a running part 1 stand with demo data through its own HTTP API (as a web guest, demo and employee_b).

Start the stand (Start.cmd), then in another window, with the address and the password the stand printed:

    python -X utf8 demo_data.py http://127.0.0.1:PORT/part1/ PASSWORD

Every step goes through the same server checks as a person in the browser; nothing is written to the database
directly. A step that fails is reported and skipped. Run it once per stand: a second run adds a second set.
The data are fictional (example.invalid contacts, a simulated booking number).
"""
import json
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

BASE = sys.argv[1].split("/part1/")[0] if len(sys.argv) > 1 else ""
PIN = sys.argv[2] if len(sys.argv) > 2 else ""
ORG = BASE + "/api/nomad-lab/"
DONE, FAILED = [], []


class Client:
    def __init__(self, user=None):
        self.jar = CookieJar()
        self.http = build_opener(HTTPCookieProcessor(self.jar))
        self.call("GET", BASE + "/api/csrf")
        if user:
            self.call("POST", BASE + "/api/login", {"username": user, "password": PIN})

    def csrf(self):
        return next(c.value for c in self.jar if c.name == "axon_part1_csrf")

    def call(self, method, url, body=None, token=None):
        headers = {"Content-Type": "application/json"}
        if method != "GET":
            headers["X-CSRFToken"] = self.csrf()
        if token:
            headers["X-Chat-Token"] = token
        data = json.dumps(body).encode() if body is not None else None
        try:
            with self.http.open(Request(url, data=data, headers=headers, method=method)) as r:
                return json.loads(r.read() or b"{}")
        except HTTPError as e:
            raise RuntimeError(f"{e.code} {e.read().decode()[:200]}") from None

    def api(self, method, path, body=None, token=None):
        return self.call(method, ORG + path, body, token)


def step(name, fn):
    try:
        result = fn()
        DONE.append(name)
        print("OK ", name, flush=True)
        return result
    except Exception as e:  # a demo filler: report and go on
        FAILED.append(f"{name}: {e}")
        print("BAD", name, e, flush=True)
        return None


def ev():
    return str(uuid.uuid4())


def guest_request(guest, admin, contact, shift_days=0, accept=True):
    """A web guest: quote (Twin, two adults) and, if asked, consent. Returns chat, case id and accepted offer id."""
    arrival = date.fromisoformat(admin.api("GET", "part1/me")["arrival"]) + timedelta(days=shift_days)
    chat = guest.api("POST", "chats", {"profile": "hotel"})
    fields = {"category": "Twin", "adults": 2, "rooms": 1, "children_ages": "none",
              "check_in": arrival.isoformat(), "check_out": (arrival + timedelta(days=2)).isoformat()}
    quote = guest.api("POST", f"chats/{chat['id']}", {"action": "quote", "case_id": chat["case_id"], "fields": fields,
                                                     "event_id": ev()}, chat["token"])
    if not quote.get("offer"):
        raise RuntimeError("no offer: " + str(quote.get("reason")))
    if accept:
        guest.api("POST", f"chats/{chat['id']}", {"action": "accept", "case_id": chat["case_id"], "offer_id": quote["offer"]["id"],
                                                 "fields": {"contact": contact}, "event_id": ev()}, chat["token"])
    return {"chat": chat, "case": chat["case_id"], "offer": quote["offer"]["id"], "fields": fields}


def staff_intake(client, name, contact, source, adults, days, comment):
    arrival = date.fromisoformat(client.api("GET", "part1/me")["arrival"]) + timedelta(days=days)
    return client.api("POST", "part1/intake", {
        "profile": "hotel", "customer": {"name": name, "contact": contact}, "source": source,
        "facts": {"adults": adults, "check_in": arrival.isoformat(), "check_out": (arrival + timedelta(days=3)).isoformat()},
        "comment": comment, "event_id": ev()})


def main():
    admin, staff, guest = Client("demo"), Client("employee_b"), Client()

    # Requests submitted by web guests, waiting for a salesperson (employee_b sees «Взять заявку»).
    for i, (contact, shift) in enumerate((("aisulu@example.invalid", 7), ("bakyt@example.invalid", 14),
                                         ("nurlan@example.invalid", 21))):
        step(f"гостевая заявка в очереди продаж {i + 1}", lambda c=contact, d=shift: guest_request(guest, admin, c, d))

    # One taken by employee_b, with a team note and a due date tomorrow.
    taken = step("гостевая заявка, взятая employee_b", lambda: guest_request(guest, admin, "dinara@example.invalid", 28))
    if taken:
        step("employee_b взял заявку", lambda: staff.api("POST", f"chats/{taken['chat']['id']}",
                                                         {"action": "take_request", "case_id": taken["case"], "event_id": ev()}))
        step("заметка employee_b", lambda: staff.api("POST", f"part1/cases/{taken['case']}/service",
                                                      {"action": "note", "text": "Гость просил номер с видом на озеро.", "event_id": ev()}))
        due = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        step("срок по заявке employee_b", lambda: staff.api("POST", f"part1/cases/{taken['case']}/service",
                                                             {"action": "due", "due": due, "expected": 0}))

    # A confirmed booking (staff confirmation with an external number).
    booked = step("гостевая заявка для брони", lambda: guest_request(guest, admin, "erlan@example.invalid", 35))
    if booked:
        def confirm():
            info = admin.api("GET", f"cases/{booked['case']}/confirmation")
            return admin.api("POST", f"cases/{booked['case']}/confirmation", {
                "event_id": ev(), "action": "confirm", "offer_id": info["offer_id"], "reason": "Бронь оформлена в Exely",
                "expected_case_revision": info["case_revision"], "expected_deal_revision": info["deal_revision"],
                "reference": "EX-2041"})
        step("бронь подтверждена (EX-2041)", confirm)

    # Requests after submission waiting for the administrator: a cancellation and a date change.
    cancel = step("гостевая заявка с просьбой отмены", lambda: guest_request(guest, admin, "gulnara@example.invalid", 42))
    if cancel:
        step("гость просит отменить", lambda: guest.api("POST", f"chats/{cancel['chat']['id']}", {
            "action": "request_cancel", "case_id": cancel["case"], "offer_id": cancel["offer"], "expected_revision": 0,
            "event_id": ev()}, cancel["chat"]["token"]))
    change = step("гостевая заявка с изменением дат", lambda: guest_request(guest, admin, "marat@example.invalid", 49))
    if change:
        def change_dates():
            moved = {k: (date.fromisoformat(change["fields"][k]) + timedelta(days=7)).isoformat() for k in ("check_in", "check_out")}
            r = guest.api("POST", f"chats/{change['chat']['id']}", {
                "action": "request_change", "case_id": change["case"], "offer_id": change["offer"], "expected_revision": 0,
                "fields": moved, "event_id": ev()}, change["chat"]["token"])
            child = r["replacement"]
            if not child.get("offer"):
                raise RuntimeError("no replacement offer: " + str(child.get("reply")))
            return guest.api("POST", f"chats/{change['chat']['id']}", {
                "action": "accept", "case_id": child["case_id"], "offer_id": child["offer"]["id"],
                "fields": {"contact": "marat@example.invalid"}, "event_id": ev()}, change["chat"]["token"])
        step("гость меняет даты и подтверждает замену", change_dates)

    # Dialogues where the guest called a person (waiting for staff: «Взять диалог»).
    for contact, shift in (("olga@example.invalid", 56), ("ruslan@example.invalid", 63)):
        def call_person(c=contact, d=shift):
            r = guest_request(guest, admin, c, d, accept=False)
            guest.api("POST", f"chats/{r['chat']['id']}", {"action": "handoff", "case_id": r["case"], "event_id": ev()}, r["chat"]["token"])
        step(f"гость позвал сотрудника ({contact})", call_person)

    # Requests taken by phone or at the desk (E01), one of them moved to «В работе».
    first = step("обращение по телефону: Айгерим Садыкова", lambda: staff_intake(
        admin, "Айгерим Садыкова", "+996 555 010 203", "phone", 2, 70, "Звонила, просит ранний заезд."))
    step("обращение на стойке: Тимур Беков", lambda: staff_intake(
        admin, "Тимур Беков", "timur@example.invalid", "visit", 3, 77, "Пришёл с семьёй, нужен трёхместный."))
    step("обращение по телефону (employee_b): Ольга Ким", lambda: staff_intake(
        staff, "Ольга Ким", "+996 700 112 233", "phone", 2, 84, "Повторный гость."))
    if first:
        def to_work():
            deal = admin.api("GET", f"cases/{first['case_id']}/deal")
            option = next(o for o in deal["available"] if o["to"] == "work")
            return admin.api("POST", f"cases/{first['case_id']}/deal", {
                "to": option["to"], "expected_revision": deal["revision"], "expected_case_revision": deal["case_revision"],
                "event_id": ev()})
        step("Айгерим Садыкова: этап «В работе»", to_work)

    print(f"\nГотово: {len(DONE)} шагов, не удалось: {len(FAILED)}")
    for f in FAILED:
        print(" -", f)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")  # Cyrillic step names on a Windows console
    main()
