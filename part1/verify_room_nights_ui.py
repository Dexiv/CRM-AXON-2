"""Independent entry-level browser check, only fresh disposable PostgreSQL.

Run via stand.py --verify-room-nights [--no-integrations]. No model/provider
transport and no real booking. The ledger dates depend on stand creation but
the expected fixture counts are fixed: 6 physical units, 5 in service.
"""
from datetime import timedelta
from urllib.parse import urlencode
from uuid import uuid4

from playwright.sync_api import expect


def run(s):
    page=s.page
    page.set_default_timeout(12000)
    t=s.owner_sql("SELECT start FROM axon_inventoryledger")[0][0]
    end=t+timedelta(days=7)
    query=urlencode({"arrival":t.isoformat(),"departure":end.isoformat()})
    path="part1/room-nights?"+query
    url=s.api_url+path
    expected={"gross":42,"supply":35,"out_of_service":7,"free":31,"held":0,"confirmed":4}

    def counts():
        response=page.request.get(url); assert response.status==200,response.status
        r=response.json()
        assert r["status"]=="known" and r["source"]=="local_demo"
        assert r["actual_occupancy_rate"] is None and r["revenue"] is None
        assert not {"history","events","units","holds"}&set(r)
        assert len(r["days"])==7 and r["days"][-1]["date"]==(end-timedelta(days=1)).isoformat()
        return r

    before=counts()
    assert before["counts"]==expected,before["counts"]
    assert before["confirmed_ratio"]==before["blocked_ratio"]==4/35
    assert [r["counts"]["confirmed"] for r in before["days"]]==[0,1,1,1,1,0,0]
    assert page.request.get(url,headers={"X-Chat-Token":"synthetic-noncredential"}).status==403
    assert page.request.get(url+"&arrival="+t.isoformat()).status==400
    assert page.request.get(s.api_url+"part1/room-nights?"+urlencode({"arrival":t,"departure":t+timedelta(days=31)})).status==400
    unknown=page.request.get(s.api_url+"part1/room-nights?"+urlencode({"arrival":t-timedelta(days=1),"departure":t})).json()
    assert unknown["status"]=="unknown" and unknown["counts"] is None and unknown["days"]==[]
    guest=s.context.browser.new_context()
    try:
        assert guest.request.get(url).status==403
    finally:guest.close()

    s.click("Сводка")
    panel=page.locator(".rn-panel")
    expect(panel.locator("#rn-title")).to_have_text("Номероночи: планирование")
    panel.get_by_label("Начало периода").fill(t.isoformat())
    panel.get_by_label("Выезд (не входит в период)").fill(end.isoformat())
    panel.get_by_role("button",name="Показать период").click()
    expect(panel.locator("[data-room-count=supply]")).to_have_text("35")
    for k in ("free","held","confirmed"):
        expect(panel.locator("[data-room-count="+k+"]")).to_have_text(str(expected[k]))
    expect(panel.get_by_text("Фактическая загрузка и выручка неизвестны.",exact=False)).to_be_visible()
    expect(panel.locator(".rn-table").first.locator("tbody tr")).to_have_count(7)
    panel.locator("details summary").click()
    expect(panel.locator(".rn-table").nth(1).locator("tbody tr")).to_have_count(4)

    # Staff-only synthetic hold, confirm and reschedule; analytics follows live
    # transaction outcomes rather than counting cancelled predecessors.
    a=t+timedelta(days=1);b=a+timedelta(days=1)
    action={"action":"hold","arrival":a.isoformat(),"departure":b.isoformat(),"guests":2,
            "category":"comfort","request_id":str(uuid4())}
    hold=s.post("part1/inventory/holds",action);assert hold.status==200,hold.status
    h=hold.json()["hold"]
    r=counts()
    assert r["counts"]=={**expected,"free":30,"held":1}
    assert r["days"][1]["counts"]["held"]==1
    confirmation=s.post("part1/inventory/holds",{"action":"confirm","hold_id":h["id"]})
    assert confirmation.status==200,confirmation.status
    h=confirmation.json()["hold"]
    r=counts()
    assert r["counts"]=={**expected,"free":30,"confirmed":5}
    moved=s.post("part1/inventory/holds",{**action,"action":"reschedule",
          "arrival":b.isoformat(),"departure":(b+timedelta(days=1)).isoformat(),
          "request_id":str(uuid4()),"hold_id":h["id"],"expected_state":"confirmed","expected_version":h["version"]})
    assert moved.status==200,moved.status
    h=moved.json()["hold"]
    r=counts()
    assert r["counts"]=={**expected,"free":30,"confirmed":5}
    assert r["days"][1]["counts"]["confirmed"]==1 and r["days"][2]["counts"]["confirmed"]==2
    assert s.post("part1/inventory/holds",{"action":"cancel","hold_id":h["id"]}).status==200
    assert counts()["counts"]==expected
    panel.get_by_role("button",name="Показать период").click()
    expect(panel.locator("[data-room-count=held]")).to_have_text("0")
    expect(panel.locator("[data-room-count=confirmed]")).to_have_text("4")

    # Both locale and viewport changes keep the selected data: the original
    # date values and actual supply remain, with meaningful translated labels.
    for lang,title in [("en","Room-nights: planning"),("ky","Бөлмө-түндөр: пландоо"),("ru","Номероночи: планирование")]:
        page.locator(".ax-locale select").first.select_option(lang)
        expect(panel.locator("#rn-title")).to_have_text(title)
        expect(panel.locator("input[type=date]").first).to_have_value(t.isoformat())
        expect(panel.locator("[data-room-count=supply]")).to_have_text("35")

    for width in (320,390,768):
        page.set_viewport_size({"width":width,"height":850})
        panel.scroll_into_view_if_needed()
        assert panel.evaluate("e => e.getBoundingClientRect().right <= innerWidth + 1"),width
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),width
    page.set_viewport_size({"width":1366,"height":850})

    # Editing never keeps previous totals next to new dates.
    panel.get_by_label("Начало периода").fill((t-timedelta(days=1)).isoformat())
    expect(panel.locator("[data-room-count=supply]")).to_have_count(0)
    panel.get_by_role("button",name="Показать период").click()
    expect(panel.get_by_role("status")).to_contain_text("Показатели неизвестны, а не равны нулю")
    expect(panel.locator("[data-room-count=supply]")).to_have_count(0)

    # Same signed-in user has employee membership in the second org. Source
    # unknown there; no reuse of the Nomad ledger while switching context.
    other=page.request.get(url.replace("/nomad-lab/","/steppe-hostel/")).json()
    assert other["status"]=="unknown" and other["source"]=="none" and other["counts"] is None
    page.get_by_label("Организация").select_option("steppe-hostel")
    s.click("Сводка")
    expect(panel.get_by_role("status")).to_contain_text("Показатели неизвестны, а не равны нулю")
    expect(panel.locator("[data-room-count=supply]")).to_have_count(0)

    print("PASS room-nights: actual seven-night fixture 42 gross, 35 supply, 7 excluded, 31 free, 0 held, 4 confirmed; "
          "held→confirmed→rescheduled→cancelled, exact per-day sums; guest rejected, foreign/no-source unknown; "
          "RU/EN/KY, retained dates, mobile 320/390/768, no occupancy/revenue invented.",flush=True)
