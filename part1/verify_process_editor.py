"""Process rehearsal + CAS release/rollback on actual restricted temporary PostgreSQL.

No browser/provider/customer data. Two independent HTTP client connections race.
Run from part1: uv run --no-project --python 3.12 --with-requirements ../requirements.txt
python -B verify_process_editor.py.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import uuid4

import stand
from tools import local


def verify(owner,pin):
    from django.db import connections
    from django.test import Client
    from scenarios import default_set
    org="/api/nomad-lab"
    profile=org+"/profiles/hotel"
    scenarios=org+"/part1/hotel/scenarios"

    def authenticated(name):
        c=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
        csrf=c.get("/api/csrf").json()["csrf"]
        r=c.post("/api/login",{"username":name,"password":pin},content_type="application/json",HTTP_X_CSRFTOKEN=csrf)
        assert r.status_code==200,r.content
        return c,r.json()["csrf"]

    def post(who,url,payload):
        return who[0].post(url,payload,content_type="application/json",HTTP_X_CSRFTOKEN=who[1])

    admin,staff,foreign=authenticated("demo"),authenticated("employee"),authenticated("admin2")
    other=authenticated("demo")  # independent browser session of same administrator
    p=admin[0].get(profile).json()
    state=admin[0].get(scenarios).json()
    if not state["confirmed"]:
        state=post(admin,scenarios,{"version":state["version"],"scenarios":default_set("hotel")}).json()
    candidate=deepcopy(p["config"])
    edge=next(e for e in candidate["pipeline"]["transitions"] if (e["from"],e["to"])==("work","done"))
    edge["fields"]=["category"]
    edge["when"]={"field":"category","equals":"Twin"}
    example={"role":"employee","stage":"work","facts":{},"submitted":True,
             "pending":False,"unresolved":False,"disputed":[],"reason_supplied":False}
    def body(ex=example,cfg=candidate):
        return {"action":"rehearse_process","revision":p["revision"],"config":cfg,"example":ex}
    def rehearsal(**patch):
        r=post(admin,profile,body({**example,**patch}))
        assert r.status_code==200,r.content
        return {edge["to"]:edge for edge in r.json()["transitions"]}
    with local.connect(owner) as db:
        baseline=db.execute("SELECT count(*) FROM axon_audit").fetchone()[0]
        counts=db.execute("SELECT (SELECT count(*) FROM axon_case),(SELECT count(*) FROM axon_operation),(SELECT count(*) FROM axon_profileversion)").fetchone()
    missing=rehearsal()
    assert missing["done"]["blocked_by"]=="missing_fields" and missing["done"]["missing_fields"]==["category"]
    assert missing["lost"]["status"]=="requires_reason"
    assert rehearsal(reason_supplied=True)["lost"]["status"]=="available"
    assert rehearsal(facts={"category":"Twin"})["done"]["status"]=="available"
    assert rehearsal(facts={"category":"Double"})["done"]["blocked_by"]=="condition_not_met"
    assert rehearsal(facts={"category":"Twin"},disputed=["category"])["done"]["blocked_by"]=="missing_fields"
    assert rehearsal(facts={"category":"Twin"},submitted=False)["done"]["blocked_by"]=="submission_required"
    assert rehearsal(facts={"category":"Twin"},pending=True)["done"]["blocked_by"]=="interpretation_pending"
    assert rehearsal(facts={"category":"Twin"},unresolved=True)["done"]["blocked_by"]=="operation_unresolved"
    assert rehearsal(stage="done")["work"]["blocked_by"]=="role_excluded"
    assert rehearsal(stage="done",role="admin")["work"]["status"]=="requires_reason"
    assert rehearsal(stage="done",role="admin",reason_supplied=True)["work"]["status"]=="available"
    assert post(staff,profile,body()).status_code==403
    assert post(foreign,profile,body()).status_code==403
    assert post(admin,profile,body({**example,"facts":{"contact":"private@example.invalid"}})).status_code==400
    broken=deepcopy(candidate)
    broken["profile"]["currency"]="USD"
    assert post(admin,profile,body(example,broken)).status_code==400
    with local.connect(owner) as db:
        assert baseline==db.execute("SELECT count(*) FROM axon_audit").fetchone()[0]
        assert counts==db.execute("SELECT (SELECT count(*) FROM axon_case),(SELECT count(*) FROM axon_operation),(SELECT count(*) FROM axon_profileversion)").fetchone()
    assert admin[0].get(profile).json()==p

    # Preserve a pre-publication conversation on its immutable old version.
    guest=Client(HTTP_HOST="127.0.0.1",enforce_csrf_checks=True)
    csrf=guest.get("/api/csrf").json()["csrf"]
    def opened():
        return guest.post(org+"/chats",{"profile":"hotel","opening_key":uuid4().hex*2},
                   content_type="application/json",HTTP_X_CSRFTOKEN=csrf).json()
    old=opened()
    assert old["version"]==p["active"]
    conf=deepcopy(p["config"])
    conf["pipeline"]["stages"][0]["title"]="Новые тестовые"
    saved=post(admin,profile,{"action":"save","revision":p["revision"],"config":conf})
    assert saved.status_code==200,saved.content
    p=saved.json()
    compare=post(admin,org+"/part1/hotel/compare",{"revision":p["revision"],"active":p["active"],"version":state["version"]})
    assert compare.status_code==200 and not compare.json()["failures"],compare.content
    old_review={"active":p["active"],"version":state["version"]}
    changed=post(other,scenarios,{"version":state["version"],"scenarios":state["scenarios"]})
    assert changed.status_code==200,changed.content
    state=changed.json()
    stale=post(admin,profile,{"action":"publish","revision":p["revision"],"review":old_review})
    assert stale.status_code==409 and stale.json()["error"]=="stale_scenarios",stale.content
    assert admin[0].get(profile).json()["active"]==p["active"]
    assert post(admin,profile,{"action":"publish","revision":p["revision"],"review":None}).status_code==400
    valid=post(admin,profile,{"action":"publish","revision":p["revision"],"review":{"active":p["active"],"version":state["version"]}})
    assert valid.status_code==200,valid.content
    p=valid.json()
    new=opened()
    assert new["version"]==p["active"] and new["version"]==old["version"]+1
    with local.connect(owner) as db:
        assert db.execute("SELECT version_id FROM axon_conversation WHERE id=%s",[old["id"]]).fetchone()[0]!=db.execute(
            "SELECT version_id FROM axon_conversation WHERE id=%s",[new["id"]]).fetchone()[0]

    stale_version=state["version"]
    state=post(other,scenarios,{"version":state["version"],"scenarios":state["scenarios"]}).json()
    rollback={"action":"rollback","revision":p["revision"],"number":old["version"],"note":"Synthetic rollback",
              "review":{"active":p["active"],"version":stale_version}}
    denied=post(admin,profile,rollback)
    assert denied.status_code==409 and denied.json()["error"]=="stale_scenarios",denied.content
    rollback["review"]["version"]=state["version"]
    valid=post(admin,profile,rollback)
    assert valid.status_code==200,valid.content
    p=valid.json()
    assert p["active"]==new["version"]+1

    # Race one publication and one scenario replacement. Both take the same
    # profile row lock, therefore publish may win *before* the scenario version
    # changes OR lose the reviewed revision. It cannot publish against a changed
    # scenario set unnoticed.
    conf=deepcopy(p["config"])
    conf["pipeline"]["stages"][1]["title"]="В работе тест"
    p=post(admin,profile,{"action":"save","revision":p["revision"],"config":conf}).json()
    barrier=Barrier(2)
    def job_publish():
        try:
            barrier.wait(timeout=8)
            r=post(admin,profile,{"action":"publish","revision":p["revision"],"review":{"active":p["active"],"version":state["version"]}})
            return r.status_code,r.json()
        finally:
            connections.close_all()
    def job_scenarios():
        try:
            barrier.wait(timeout=8)
            r=post(other,scenarios,{"version":state["version"],"scenarios":state["scenarios"]})
            return r.status_code,r.json()
        finally:
            connections.close_all()
    with ThreadPoolExecutor(2) as pool:
        a,b=pool.submit(job_publish),pool.submit(job_scenarios)
        publish_out,scenario_out=a.result(timeout=15),b.result(timeout=15)
    assert scenario_out[0]==200,scenario_out
    final=admin[0].get(profile).json()
    if publish_out[0]==200:
        assert final["active"]==p["active"]+1
        with local.connect(owner) as db:
            note=db.execute("SELECT payload->'scenarios_version' FROM axon_audit WHERE topic='part1.publish_note' AND (payload->>'version')::int=%s ORDER BY created_at DESC LIMIT 1",[final["active"]]).fetchone()
            assert note==(state["version"],)
    else:
        assert publish_out==(409,{"error":"stale_scenarios"}) and final["active"]==p["active"],publish_out
    print("PASS: restricted-role hypothetical transitions, no writes, role/private gates, stale publish/rollback, pinned conversations, concurrent scenario/publication serialization")


if __name__=="__main__":
    from django.db import connections
    from tools import local
    import secrets
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        try:
            stand.initialize(owner,pin)
            verify(owner,pin)
        finally:
            connections.close_all()

