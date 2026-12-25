"""AXON 0.34. Offline CRM changes and cancellations under the restricted database role."""
from functools import partial
import json
from pathlib import Path
import platform
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4

from pilot26 import PROFILES, pilot, publish, require


SCENARIOS = {
    "hotel": dict(fields=dict(check_in="2027-03-05", check_out="2027-03-07", category="Twin",
                              adults=2, rooms=1, children_ages="none"),
                  change=dict(check_out="2027-03-08"), remove=[], totals=["10000.00", "15000.00"]),
    "sport": dict(fields=dict(service="yoga", kind="class", participants=2, session_id="slot-1"),
                  change=dict(kind="membership", participants=3), remove=["session_id"],
                  totals=["1000.00", "9000.00"]),
}


def evidence(case, offer):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Case, CaseEvent, Offer, Operation

    with transaction.atomic():
        tenant = scope("nomad-lab")
        row = Case.objects.get(tenant=tenant, pk=case)
        record = Operation.objects.values().get(case=row)
        accepted = CaseEvent.objects.get(case=row, kind="consent")
        require(row.stage == "requested" and record["kind"] == "request" and record["state"] == "succeeded"
                and str(record["offer_id"]) == offer and accepted.payload == {"offer_id": offer},
                "invalid consent or CRM operation")
        return (row.fields, row.revision, Offer.objects.values().get(case=row), record,
                list(CaseEvent.objects.filter(case=row).order_by("seq").values()))


def exercise(admin, profile, scenario):
    from django.test import Client
    from axon.test_api import command

    guest = Client(HTTP_HOST="localhost")
    opened = pilot.post(guest, pilot.BASE + "/chats", {"profile": profile})
    guest.defaults["HTTP_X_CHAT_TOKEN"] = opened["token"]
    url = pilot.BASE + "/chats/" + opened["id"]
    parent = opened["case_id"]

    def submit(case, offer, contact):
        event = command("accept", case_id=case, offer_id=offer, fields={"contact": contact})
        require(pilot.post(guest, url, event)["stage"] == "requested"
                and pilot.post(guest, url, event)["duplicate"], "consent replay")
        return evidence(case, offer)

    def queue(*expected):
        result = admin.get(pilot.BASE + "/aftercare").json()
        require(result["requests"] == list(expected) and result["after"] is None, "review queue")

    def approve(case, offer, revision, states):
        review = f"{pilot.BASE}/cases/{case}/aftercare"
        event = command("approve", offer_id=offer, expected_revision=revision, reason="Учебная проверка")
        result = pilot.post(admin, review, event)["aftercare"]
        require(result["state"] == "approved" and result["revision"] == revision + 1
                and pilot.post(admin, review, event)["duplicate"], "approval replay")
        rows = admin.get(review).json()["history"]
        require([entry["state"] for entry in reversed(rows)] == states
                and all(entry["offer_id"] == offer for entry in rows), "history mismatch")
        queue()
        return result

    queue()
    old = pilot.post(guest, url, command("quote", case_id=parent, fields=scenario["fields"]))["offer"]
    original = submit(parent, old["id"], "first@example.invalid")
    change = command("request_change", case_id=parent, offer_id=old["id"],
                     expected_revision=0, fields=scenario["change"])
    created = pilot.post(guest, url, change)
    draft, fresh = created["aftercare"], created["replacement"]["offer"]
    child = draft["replacement_case_id"]
    require(draft["state"] == "draft" and child != parent and fresh["id"] != old["id"]
            and pilot.post(guest, url, change)["duplicate"], "replacement draft")
    prices = [old["total"], fresh["total"]]
    require(prices == scenario["totals"] and all(o["currency"] == "KGS" and o["simulation"]
                                               for o in (old, fresh)), "fixture pricing")
    expected = scenario["fields"] | scenario["change"]
    for key in scenario["remove"]:
        del expected[key]
    detail = admin.get(url, {"case_id": child}).json()
    require(detail["fields"] == expected and not detail["operations"], "premature submission or field leak")
    queue(draft)
    premature = command("approve", offer_id=old["id"], expected_revision=1, reason="Проверка до согласия")
    blocked = admin.post(f"{pilot.BASE}/cases/{parent}/aftercare", premature, content_type="application/json")
    require(blocked.status_code == 409 and blocked.json()["error"] == "replacement_consent_required",
            "approval without new consent")
    queue(draft)
    replacement = submit(child, fresh["id"], "second@example.invalid")
    pending = guest.get(url, {"case_id": parent}).json()["aftercare"]
    require(pending == draft | dict(state="pending", revision=2), "missing consent link")
    queue(pending)
    approved = approve(parent, old["id"], 2, ["draft", "pending", "approved"])
    retired = command("request_cancel", case_id=parent, offer_id=old["id"], expected_revision=3)
    blocked = guest.post(url, retired, content_type="application/json")
    require(blocked.status_code == 409 and blocked.json()["error"] == "request_retired", "original reopened")
    cancel = command("request_cancel", case_id=child, offer_id=fresh["id"], expected_revision=0)
    cancellation = pilot.post(guest, url, cancel)["aftercare"]
    require(cancellation["state"] == "pending" and cancellation["kind"] == "cancel"
            and cancellation["case_id"] == child, "wrong cancellation")
    queue(cancellation)
    cancelled = approve(child, fresh["id"], 1, ["pending", "approved"])
    require(guest.get(url, {"case_id": parent}).json()["aftercare"] == approved
            and guest.get(url, {"case_id": child}).json()["aftercare"] == cancelled
            and evidence(parent, old["id"]) == original and evidence(child, fresh["id"]) == replacement,
            "submission evidence changed")
    return dict(quote_kgs=prices, change=approved["state"], cancellation=cancelled["state"],
                original_protected=True, premature_approval_blocked=True, consents=2, queue_empty=True)


def isolation():
    from django.db import connection, transaction
    from axon.channels.http import scope

    with transaction.atomic(), connection.cursor() as cursor:
        scope("nomad-lab")
        cursor.execute("SELECT current_user, count(*) FROM axon_aftercare")
        role, own = cursor.fetchone()
        cursor.execute("SELECT set_config('axon.tenant_id', %s, true)", [str(uuid4())])
        cursor.execute("SELECT count(*) FROM axon_aftercare")
        other, = cursor.fetchone()
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM axon_aftercare")
        unscoped, = cursor.fetchone()
    require(role == "axon_runtime" and own == 5 * len(SCENARIOS) and other == unscoped == 0, "RLS failure")
    return dict(role=role, own=own, other=other, unscoped=unscoped)


def run():
    import django
    import psycopg

    code = pilot.code_hash()
    # Keep seed_demo's progress on stderr and reserve stdout for a single JSON document.
    with patch("tools.local.subprocess.run", partial(subprocess.run, stdout=sys.stderr)), \
            pilot.database() as (admin, initial, postgres):
        require(initial == pilot.APPROVED_PROFILES and publish(admin) == PROFILES, "profile drift")
        with patch("django.utils.timezone.now", return_value=pilot.START), \
                patch("axon.workflow.Pending.resolve", side_effect=AssertionError("unexpected model call")):
            results = {name: exercise(admin, name, spec) for name, spec in SCENARIOS.items()}
            rls = isolation()
    require(code == pilot.code_hash(), "sources changed during smoke test")
    return dict(code=code, mode="offline", script=pilot.file_hash(Path(__file__)), cases=pilot.digest(SCENARIOS),
                profiles={k: PROFILES[k] for k in SCENARIOS}, clock=pilot.START.isoformat(),
                python=platform.python_version(), django=django.get_version(), psycopg=psycopg.__version__,
                postgres=postgres, model=None, external_calls=0, rls=rls, results=results)


if __name__ == "__main__":
    require(not sys.argv[1:], "unexpected arguments")
    print(json.dumps(run(), separators=(",", ":")))
