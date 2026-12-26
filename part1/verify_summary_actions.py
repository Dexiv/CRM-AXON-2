"""Fresh disposable CRM: exact Summary presets, role scope and pinned reports.

Actual browser and server, synthetic cases only, no live model or channels.
Run via stand.py --verify-summary [--no-integrations].
"""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import uuid4
import csv
import io

from playwright.sync_api import expect
from verify_flows import guest_post, relogin
from verify_p2 import queue_rows, get, human_chat


def run(s):
    p=s.page; p.set_default_timeout(15000)
    tenant_key="nomad-lab"
    base_date=s.owner_sql("SELECT start FROM axon_inventoryledger")[0][0]
    # Two nights in regular synthetic pricing, away from the documented peaks
    # and blocked room-night fixtures. Dates remain valid as the stand advances.
    arrival=base_date+timedelta(days=20)
    for a,b in [(date(2026,12,31),date(2027,1,4)),(date(2027,1,30),date(2027,2,2)),(date(2027,3,15),date(2027,3,16))]:
        if arrival<b and arrival+timedelta(days=2)>a:arrival=b
    facts={"check_in":arrival.isoformat(),"check_out":(arrival+timedelta(days=2)).isoformat(),
           "adults":2,"rooms":1,"children_ages":"none","category":"Twin"}

    def new(profile="hotel"):
        r=s.post("chats",{"profile":profile});assert r.status==200,r.status
        return r.json()
    def waiting(profile="hotel"):
        chat=new(profile)
        r=guest_post(s,chat["id"],{"action":"handoff","case_id":chat["case_id"]},chat["token"])
        assert r.status==200,r.status
        return chat
    def submitted(chat):
        q=guest_post(s,chat["id"],{"action":"quote","case_id":chat["case_id"],"fields":facts},chat["token"])
        assert q.status==200 and q.json().get("offer"),(q.status,q.json().get("error"),q.json().get("quote_guidance"))
        r=guest_post(s,chat["id"],{"action":"accept","case_id":chat["case_id"],
                     "offer_id":q.json()["offer"]["id"],"fields":{"contact":"qa@example.invalid"}},chat["token"])
        assert r.status==200,r.status
        assert get(s,"cases/"+chat["case_id"]+"/deal")["submission_verified"]
    def lose(chat):
        cid=chat["case_id"]; d=get(s,"cases/"+cid+"/deal")
        opt=next(x for x in d["available"] if x["kind"]=="lost")
        moved=s.post("cases/"+cid+"/deal",{"to":opt["to"],"reason":"Synthetic refusal QA",
                     "expected_revision":d["revision"],"expected_case_revision":d["case_revision"],"event_id":str(uuid4())})
        assert moved.status==200,moved.status
    def due(chat,stale=False):
        cid=chat["case_id"]; body={"action":"due","due":(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),"expected":0}
        r=s.post("part1/cases/"+cid+"/service",body);assert r.status==200,r.status
        if stale:
            r=s.post("part1/cases/"+cid+"/service",{**body,"due":(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()})
            assert r.status==409,r.status

    old=waiting()
    sport=waiting("sport")
    active=human_chat(s); due(active,True)
    terminal=human_chat(s); due(terminal); lose(terminal)
    sale=new(); submitted(sale)
    review=new(); lose(review); submitted(review)

    # Publish through actual profile service on the disposable runtime DB, not
    # by mutating immutable snapshots. The dedicated process editor test
    # covers candidate review, rehearsal and CAS separately.
    from concurrent.futures import ThreadPoolExecutor
    def publish_title():
        # Playwright's sync facade has an active event loop on the test
        # thread: Django must use a separate synchronous worker connection.
        from django.db import connections
        from axon.models import Organization,Membership,Profile
        from axon import studio
        from verify_holiday_policy import scope
        try:
            tenant=Organization.objects.get(slug=tenant_key)
            actor=Membership.objects.get(tenant=tenant,user__username="demo")
            with scope(tenant):
                profile=Profile.objects.select_related("active").get(tenant=tenant,code="hotel")
                old_v=profile.active.number
                cfg=deepcopy(profile.active.config); init=cfg["pipeline"]["initial"]
                entry=next(x for x in cfg["pipeline"]["stages"] if x["id"]==init)
                old_title=entry["title"]; entry["title"]="Проверка нового названия"
                saved=studio.change(tenant,actor,"hotel",{"action":"save","revision":profile.draft_revision,"config":cfg})
                published=studio.change(tenant,actor,"hotel",{"action":"publish","revision":saved.draft_revision})
                return old_v,old_title,published.active.number
        finally:connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as executor:
        old_v,old_title,new_v=executor.submit(publish_title).result(timeout=15)
    assert new_v!=old_v
    fresh=waiting()

    presets={"takeover":{"closed":"0","mode":"waiting","attention":"takeover"},
             "sales":{"closed":"0","attention":"sales"},
             "review":{"closed":"all","attention":"review"},
             "late":{"closed":"0","overdue":1}}
    def summary(profile="hotel",closed="all",**kw):
        return get(s,"part1/summary?"+urlencode({"profile":profile,"closed":closed,**kw}))
    def compare(profile="hotel",expected_role="admin"):
        report=summary(profile)
        assert report["role"]==expected_role and report["source"]=="crm_ledger" and report["actual_revenue"] is None
        assert report["money"]["confirmed"]["verification_limit"]==300
        rows=queue_rows(s,profile=profile,closed="all")
        assert report["total"]==report["scope"]["visible"]==len(rows)
        details=rows if expected_role=="admin" else [r for r in rows if r["assignee"]==me()]
        assert report["scope"]["details"]==len(details)
        actual=Counter((r["profile"],r["version"],r["deal_stage"],r["stage_title"]) for r in details)
        output={(r["profile"],r["version"],r["stage"],r["title"]):r["count"] for r in report["stage_groups"]}
        assert actual==output,(actual,output)
        for name,filters in presets.items():
            expected=queue_rows(s,profile=profile,**filters)
            assert report["actions"][name]==len(expected),(name,report["actions"],len(expected))
        closed=summary(profile,"1")
        assert closed["actions"]==report["actions"],(closed["actions"],report["actions"])
        # Main report obeys its filter; action panel intentionally does not.
        assert closed["scope"]["visible"]==len(queue_rows(s,profile=profile,closed="1"))
        return report
    def me():return get(s,"part1/me")["member"]

    report=compare()
    assert report["actions"]=={"takeover":2,"sales":2,"review":1,"late":1},report["actions"]
    assert sale["case_id"] in {r["id"] for r in queue_rows(s,profile="hotel",closed="0",attention="sales")}
    assert review["case_id"] in {r["id"] for r in queue_rows(s,profile="hotel",closed="all",attention="review")}
    assert terminal["case_id"] not in {r["id"] for r in queue_rows(s,profile="hotel",closed="0",overdue=1)}
    assert (old_v,old_title) in {(x["version"],x["title"]) for x in report["stage_groups"]}
    assert (new_v,"Проверка нового названия") in {(x["version"],x["title"]) for x in report["stage_groups"]}
    assert compare("sport")["actions"]=={"takeover":1,"sales":0,"review":0,"late":0}
    assert p.request.get(s.api_url+"part1/queue?attention=nope").status==400
    assert p.request.get(s.api_url+"part1/queue?attention=sales&attention=review").status==400

    # CSV's next action comes from the same derived work object as the queue,
    # with legacy next only on old server contract.
    lines=list(csv.reader(io.StringIO(get(s,"part1/export/queue?profile=hotel&closed=all")["csv"]),delimiter=";"))
    found={r["id"]:r for r in queue_rows(s,profile="hotel",closed="all")}
    for row in lines[1:]:assert row[10]==(found[row[0]].get("work") or {}).get("label",found[row[0]]["next"])

    s.click("Сводка")
    p.get_by_label("Профиль").select_option("hotel")
    region=p.locator("section.ops-report")
    expect(region.locator("#summary-action-title")).to_have_text("Очередь действий")
    expect(region.get_by_role("table",name="По этапам сделки")).to_contain_text("Проверка нового названия")
    expect(region.get_by_role("table",name="По этапам сделки")).to_contain_text(old_title)
    expect(region.get_by_role("table",name="Суммы")).to_contain_text("Фактическая выручка")
    expect(region.get_by_role("table",name="Суммы")).to_contain_text("Неизвестно")
    # Exercise the real cap branch with two actual evidence-backed cases but
    # a temporarily lowered bound; creating 301 synthetic conversations would
    # only make the regression slow. Production constant remains 300.
    from unittest.mock import patch
    import report as reporting
    with patch.object(reporting,"CONFIRM_LIMIT",1):
        partial=summary()["money"]["confirmed"]
        assert partial["truncated"] and partial["verification_limit"]==partial["checked_count"]==1
        assert partial["count"]==1
        s.click("Обновить сводку")
        expect(region.get_by_role("table",name="Суммы")).to_contain_text("частичный итог")
        expect(region.get_by_text("Лимит проверки заявок за один расчёт: 1",exact=False)).to_be_visible()
    s.click("Обновить сводку")
    expect(region.get_by_role("table",name="Суммы")).not_to_contain_text("частичный итог")
    for key,filters in presets.items():
        expect(region.locator("[data-action-count="+key+"]")).to_have_text(str(report["actions"][key]))
        def matches(response):
            values=parse_qs(urlparse(response.url).query)
            return "/part1/queue?" in response.url and all(values.get(k)==[str(v)] for k,v in filters.items()) and values.get("profile")==["hotel"]
        with p.expect_response(matches) as receipt:
            region.locator("[data-summary-preset="+key+"]").click()
        assert receipt.value.status==200
        expect(p.get_by_role("heading",name="Заявки",level=1)).to_be_visible()
        s.click("Сводка")
        expect(region.locator("#summary-action-title")).to_be_visible()
    for lang,title in (("en","Action queue"),("ky","Аткарыла турган иштер"),("ru","Очередь действий")):
        p.locator(".ax-locale select").first.select_option(lang)
        expect(region.locator("#summary-action-title")).to_have_text(title)
        expect(region.locator("[data-action-count=takeover]")).to_have_text("2")
    for width in (320,390,768):
        p.set_viewport_size({"width":width,"height":850})
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),width
    p.set_viewport_size({"width":1366,"height":850})

    # An employee sees visible unassigned candidates but cannot see private
    # stages, sums or review evidence of cases owned by someone else.
    relogin(s,"employee_b")
    emp=compare(expected_role="employee")
    assert emp["workload"] is None and emp["scope"]["details"]==0
    assert emp["actions"]=={"takeover":2,"sales":2,"review":0,"late":0},emp["actions"]
    assert p.request.get(s.api_url+"part1/journal").status==403
    relogin(s,"admin2")
    assert p.request.get(s.api_url+"part1/summary").status==403
    assert p.request.get(s.api_url+"part1/queue?attention=sales").status==403
    relogin(s,"demo")
    print("PASS CRM Summary: exact profile-wide takeover/sales/review/late, open and terminal due, stale write, "
          "role/tenant isolation, two pinned version labels, historical money not revenue, same queue CSV action, "
          "every drilldown exact, RU/KY/EN and 320/390/768 widths.",flush=True)
