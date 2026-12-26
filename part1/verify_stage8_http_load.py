"""Bounded real HTTP workload on the disposable local AXON entry application.

Not production throughput/SLA. Uses stand.initialize + stand.browser_server
(single-server local WSGI), four simultaneous clients, a tiny synthetic DB,
no providers, no real guest records, and no writes during the timed sample
except read-only availability POST. Latency includes local HTTP and JSON decoding.
Run from part1:
uv run --no-project --python 3.12 --with-requirements ../requirements.txt python -B verify_stage8_http_load.py
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.cookiejar import CookieJar
import json
import math
import os
import secrets
import statistics
from threading import Barrier, Thread
from time import perf_counter
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPCookieProcessor, ProxyHandler

# Explicit synthetic local mode; never read .env.stand or inherit provider configuration.
for key in tuple(os.environ):
    if key.upper().startswith(("AXON_","DJANGO_","LAB_","OPENAI_","GEMINI_","GOOGLE_","TELEGRAM_","OPENROUTER_")):
        del os.environ[key]
os.environ["LAB_NO_INTEGRATIONS"]="1"
import stand
from tools import local

CLIENTS=4
READS=12
SEED=12
ORG="/api/nomad-lab"


class Browser:
    def __init__(self,base):
        self.base=base
        self.opener=build_opener(ProxyHandler({}),HTTPCookieProcessor(CookieJar()))
        self.csrf=self.request("/api/csrf")[1]["csrf"]
    def request(self,path,body=None):
        payload=None if body is None else json.dumps(body,ensure_ascii=False).encode("utf-8")
        headers={"Accept":"application/json"}
        if payload is not None:headers.update({"Content-Type":"application/json","X-CSRFToken":self.csrf,"Origin":self.base})
        req=Request(self.base+path,data=payload,headers=headers)
        try:
            with self.opener.open(req,timeout=12) as result:
                code=result.status;data=json.loads(result.read())
        except HTTPError as e:
            code=e.code
            try:data=json.loads(e.read())
            except (ValueError,UnicodeDecodeError):data={}
        return code,data
    def login(self,user,pin):
        status,data=self.request("/api/login",{"username":user,"password":pin})
        assert status==200,"synthetic login failed"
        self.csrf=data["csrf"]


def counts(owner):
    with local.connect(owner) as db:
        return tuple(db.execute("SELECT count(*) FROM "+table).fetchone()[0] for table in
                     ("axon_case","axon_conversation","axon_inventoryhold","axon_submission"))


def run(owner,base,pin):
    from django.utils import timezone
    today=timezone.localdate()
    a,b=[(today+timedelta(days=n)).isoformat() for n in (15,17)]
    stay={"arrival":a,"departure":b}
    browse=Browser(base)
    start_counts=counts(owner)
    for _ in range(SEED):
        status,r=browse.request(ORG+"/chats",{"profile":"hotel","opening_key":secrets.token_hex(32)})
        assert status==200 and r.get("case_id"),"synthetic setup failed"
    baseline=counts(owner)
    assert baseline[0]-start_counts[0]==SEED and baseline[2:]==start_counts[2:],"setup created more than synthetic conversations"

    basic=[
        ("queue",ORG+"/part1/queue?profile=hotel&closed=all&limit=50"),
        ("inbox",ORG+"/part1/inbox?filter=all"),
        ("customers",ORG+"/part1/customers"),
        ("summary",ORG+"/part1/summary?profile=hotel&closed=all"),
        ("notifications",ORG+"/part1/notifications"),
        ("availability",ORG+"/part1/inventory?"+urlencode({**stay,"guests":2,"category":"comfort"})),
        ("calendar",ORG+"/part1/inventory/calendar?"+urlencode(stay)),
        ("room-nights",ORG+"/part1/room-nights?"+urlencode(stay)),
    ]
    admin=basic+[("channels",ORG+"/channels"),("members",ORG+"/part1/members"),
                 ("profile",ORG+"/profiles/hotel"),("summary-sport",ORG+"/part1/summary?profile=sport&closed=all")]
    employee=basic+[("me",ORG+"/part1/me"),("queue-sport",ORG+"/part1/queue?profile=sport&closed=all&limit=50"),
                    ("summary-sport",ORG+"/part1/summary?profile=sport&closed=all"),
                    ("greeting",ORG+"/part1/web-chat?profile=hotel")]
    clients=[Browser(base) for _ in range(CLIENTS)]
    clients[0].login("demo",pin);clients[1].login("demo",pin);clients[2].login("employee",pin)
    workloads=[[(name,path,None) for name,path in admin],
               [(name,path,None) for name,path in reversed(admin)],
               [(name,path,None) for name,path in employee],
               [("guest-ask",ORG+"/part1/availability/ask",{"profile":"hotel","language":("ru","ky","en")[i%3],
                 "query":{**stay,"guests":2,"category":"comfort","adults_only":True,"nearby":False}}) for i in range(READS)]]
    assert all(len(w)==READS for w in workloads)
    gate=Barrier(CLIENTS)
    def worker(i):
        rows=[];gate.wait(timeout=10)
        for name,path,body in workloads[i]:
            started=perf_counter()
            try:
                status,data=clients[i].request(path,body)
                valid=status==200 and isinstance(data,dict)
                if name=="guest-ask":valid=valid and data.get("source")=="local_demo" and data.get("decision")=="available"
                if name=="calendar":valid=valid and data.get("status")=="known" and (data.get("can_manage")== (i<2))
                if name=="availability":valid=valid and data.get("source")=="local_demo" and data.get("status")=="available"
                rows.append((name,status,1000*(perf_counter()-started),bool(valid)))
            except (OSError,ValueError,TimeoutError):
                rows.append((name,0,1000*(perf_counter()-started),False))
        return rows
    began=perf_counter()
    with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
        rows=[row for batch in pool.map(worker,range(CLIENTS)) for row in batch]
    wall=perf_counter()-began
    assert counts(owner)==baseline,"read sample changed cases, holds or submissions"
    # Separate expected role-guard probes, excluded from timed throughput.
    assert clients[3].request(ORG+"/part1/inventory?"+urlencode({**stay,"guests":2}))[0]==403
    assert clients[2].request(ORG+"/part1/members")[0]==403
    assert clients[2].request("/api/steppe-hostel/part1/queue?profile=hotel&closed=all")[0]==403

    values=sorted(r[2] for r in rows)
    def stats(samples):
        v=sorted(samples)
        return {"n":len(v),"median_ms":round(statistics.median(v),2),"p95_nearest_rank_ms":round(v[math.ceil(.95*len(v))-1],2),"max_ms":round(v[-1],2)}
    report={"scope":"single-server loopback WSGI + disposable PostgreSQL; not production SLA",
            "seeded_cases":SEED,"concurrent_clients":CLIENTS,"requests":len(rows),
            "success":sum(r[3] for r in rows),"errors":sum(not r[3] for r in rows),
            "statuses":{str(code):sum(r[1]==code for r in rows) for code in sorted({r[1] for r in rows})},
            "wall_s":round(wall,3),"latency":stats(values),
            "samples":{name:stats([r[2] for r in rows if r[0]==name]) for name in sorted({r[0] for r in rows})},
            "role_refusals":3,"read_side_effects":0}
    print("LOCAL_HTTP_SAMPLE "+json.dumps(report,sort_keys=True,ensure_ascii=True),flush=True)
    errors=[(r[0],r[1]) for r in rows if not r[3]]
    assert not errors,("unexpected HTTP response",errors)


def main():
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        app=stand.initialize(owner,pin)
        from django.db import connections
        try:
            with stand.browser_server(app) as server:
                t=Thread(target=server.serve_forever,daemon=True);t.start()
                try:run(owner,f"http://127.0.0.1:{server.server_port}",pin)
                finally:server.shutdown();t.join()
        finally:connections.close_all()


if __name__=="__main__":main()

