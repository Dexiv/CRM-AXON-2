"""0.55. Observations in the disposable lab, scoped to one guest and their current case."""
from stage49 import CONTACT, pilot, submission


def observe(opened, event=None):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit, Case, Operation, Submission, CaseEvent

    with transaction.atomic():
        tenant = scope("nomad-lab")
        # A missing RLS context must fail, not look like an empty database.
        case = Case.objects.get(tenant=tenant, conversation_id=opened["id"], pk=opened["case_id"])
        row = dict(operations=Operation.objects.filter(tenant=tenant, case=case).count(),
                   submissions=Submission.objects.filter(tenant=tenant, case=case).count(),
                   consents=CaseEvent.objects.filter(tenant=tenant, case=case, kind="consent").count())
        if event:
            memory = case.focus.get("comparisons", {})
            row["focus"] = {k:memory[k] for k in ("preferred", "declined", "recent") if k in memory}
            audit = Audit.objects.get(tenant=tenant, topic="case.command", payload__case=opened["case_id"],
                                      payload__event=event).payload
            # Session comparisons are read-only estimates. The case fields
            # intentionally stay at the initial group until explicit preparation.
            session = case.focus.get("session_preview") or {}
            preview = audit.get("preview") or {}
            if isinstance(preview, dict) and preview:
                row["preview"] = {k: preview[k] for k in ("quantity", "stock", "total") if k in preview}
            if "recent" in session:
                row["focus"]["session_recent"] = session["recent"]
            reading = audit.get("interpretation", {})
            row.update(reason=reading.get("reason"), checks=(reading.get("usage") or {}).get("checks", []),
                       comparison=(audit.get("comparison") or {}).get("total"))
        return row


def queue(admin, opened):
    rows = admin.get(pilot.BASE + "/cases?stage=requested").json()["cases"]
    return [r for r in rows if r["id"] == opened["case_id"] and r["chat_id"] == opened["id"]]


def confirm(client, admin, opened, displayed):
    """Explicit form action. Never take an offer reference from a model or silently refresh it."""
    from axon.test_api import command
    url = pilot.BASE + "/chats/" + opened["id"]
    case = opened["case_id"]
    current = client.get(url).json()
    if (not displayed or displayed != current.get("offer") or not displayed.get("simulation")
            or current["case_id"] != case or current["stage"] != "offered"):
        return dict(action="blocked", reason="no_current_displayed_offer")
    if queue(admin, opened) or any(observe(opened).values()):
        raise RuntimeError("premature submission")
    oid = displayed["id"]
    event = command("accept", case_id=case, offer_id=oid, fields={"contact": CONTACT})
    reply = pilot.post(client, url, event)
    duplicate = pilot.post(client, url, event)
    fresh = client.post(url, dict(event, event_id=command("accept")["event_id"]), content_type="application/json")
    proof = submission(case, case, oid, event["event_id"], current["fields"], 1)
    staff = admin.get(url).json()
    receipt = admin.get(f"{pilot.BASE}/cases/{case}/confirmation").json()
    observations = observe(opened)
    stored = next(entry for entry in staff["offer_history"] if entry["id"] == oid)
    if not (duplicate.get("duplicate") and fresh.status_code == 409
            and proof["stage"] == reply["stage"] == "requested" and proof["operation"] == "request"
            and proof["state"] == "succeeded" and proof["consent"] and proof["receipt"]
            and observations["operations"] == observations["consents"] == 1
            and staff["contacts"] == {"contact": CONTACT} and staff["contact_source"] == "case"
            and stored["evidence"]["calculation"] == displayed["calculation"]
            and stored["evidence"]["rate_id"] == displayed["rate_id"]
            and stored["evidence"]["item"]["total"] == displayed["total"]
            and len(queue(admin, opened)) == 1 and receipt["submitted"] and receipt["simulation"]
            and not receipt["operations"] and receipt["offer_id"] == oid and CONTACT not in reply["reply"]):
        raise RuntimeError("receipt or scope mismatch")
    return dict(action="accept", reply=reply["reply"], stage=reply["stage"], total=displayed["total"],
                verified_calculation=stored["evidence"]["calculation"], rate=displayed["rate_id"],
                duplicate=True, second_submit=fresh.status_code, sales_queue=True, contact_bound=True,
                booking_confirmed=False, **observations)


def receive(client, opened, displayed, log, *, take_now=False):
    """Inspect the employee view and exchange manually typed synthetic messages."""
    from django.contrib.auth import get_user_model
    from django.test import Client
    from axon.test_api import command
    staff = Client(HTTP_HOST="localhost")
    staff.force_login(get_user_model().objects.get(username="lab-sales"))
    url = pilot.BASE + "/chats/" + opened["id"]
    case = opened["case_id"]
    query = {"case_id": case}

    def listed():
        return [row for row in staff.get(pilot.BASE + "/cases?queue=sales").json()["cases"]
                if row["id"] == case]

    rows = listed()
    waiting = displayed is None
    if waiting:
        if rows:
            raise RuntimeError("chat-only request visible as sale")
        rows = [r for r in staff.get(pilot.BASE + "/cases?mode=waiting").json()["cases"] if r["id"] == case]
    if (len(rows) != 1 or not waiting and set(rows[0]) != {"id", "stage", "updated_at", "chat_id"}
            or staff.get(url, query).status_code != 404):
        raise RuntimeError("sales visibility")
    log(dict(action="waiting" if waiting else "queued", employee_visible=True, private_before_take=True))
    option = "/take" if take_now else input("employee (/take, /after for sales or /back)> ").strip()
    if option == "/after":
        return option
    if option != "/take":
        return
    event = command("take" if waiting else "take_request", case_id=case)
    receipt = pilot.post(staff, url, event)
    duplicate = pilot.post(staff, url, event)
    detail = staff.get(url, query).json()
    if (listed() or detail["case_id"] != case or receipt["mode"] != "human" or not duplicate.get("duplicate")
            or not any(m["author"] == "client" for m in staff.get(
                url, {"case_id": opened.get("original_case", case)}).json()["messages"])):
        raise RuntimeError("employee context mismatch")
    evidence = {}
    if waiting:
        if detail["contacts"] or any(observe(opened).values()):
            raise RuntimeError("chat-only request created a sale or contact")
    else:
        stored = next(x for x in detail["offer_history"] if x["id"] == displayed["id"])
        if (detail["contacts"] != {"contact": CONTACT} or detail["reason"] != "sales_request"
                or stored["evidence"]["calculation"] != displayed["calculation"]
                or stored["evidence"]["item"]["total"] != displayed["total"]):
            raise RuntimeError("employee sale mismatch")
        evidence = dict(total=displayed["total"], calculation=stored["evidence"]["calculation"])
    log(dict(action=event["action"], mode=detail["mode"], contact_verified=not waiting,
             target=detail["case_number"], original_visible=True, messages=len(detail["messages"]),
             reason=detail["reason"], duplicate=True, **evidence, **observe(opened)))
    deal_url = f"{pilot.BASE}/cases/{case}/deal"
    reviewed = None
    while True:
        line = input("human (/client text, /reply text, /deal, /move target reason, /back)> ").strip()
        if line == "/back":
            return
        who, _, body = line.partition(" ")
        if who == "/deal":
            reviewed = staff.get(deal_url).json()
            log(dict(action=who, actor="employee", stage=reviewed["stage"],
                     available=[edge["to"] for edge in reviewed["available"]],
                     submitted=reviewed["submission_verified"], **observe(opened)))
            continue
        if who == "/move" and reviewed:
            target, _, reason = body.partition(" ")
            if target not in [edge["to"] for edge in reviewed["available"]]:
                print("Select an available stage")
                continue
            move = dict(event_id=command("move")["event_id"], to=target, expected_revision=reviewed["revision"],
                        expected_case_revision=reviewed["case_revision"])
            if reason:
                move["reason"] = reason
            before = observe(opened)
            result = pilot.post(staff, deal_url, move)
            repeated = pilot.post(staff, deal_url, move)
            latest = staff.get(deal_url).json()
            if (not repeated["duplicate"] or latest["stage"] != target or latest["revision"] != reviewed["revision"]+1
                    or observe(opened) != before or result["kind"] != latest["kind"]):
                raise RuntimeError("employee transition mismatch")
            reviewed = None
            log(dict(action=who, actor="employee", stage=target, kind=result["kind"], duplicate=True, **before))
            continue
        if who not in ("/client", "/reply") or not body:
            continue
        guest = who == "/client"
        sender, receiver = (client, staff) if guest else (staff, client)
        reviewed = None
        before = receiver.get(url, query).json()["messages"]
        event = command("message" if guest else "reply", case_id=case, text=body)
        reply = pilot.post(sender, url, event)
        repeated = pilot.post(sender, url, event)
        after = receiver.get(url, query).json()["messages"]
        if (reply["mode"] != "human" or not repeated.get("duplicate") or len(after) != len(before)+1
                or after[-1]["author"] != ("client" if guest else "employee") or after[-1]["body"] != body):
            raise RuntimeError("manual delivery mismatch")
        log(dict(action=who, body=body, received_once=True, mode=reply["mode"], **observe(opened)))

