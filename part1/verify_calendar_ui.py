"""Stage 6 browser acceptance for the synthetic inventory calendar.

Runs only inside the disposable local stand. No live model, PMS, guest, payment,
hotel reservation, or external channel. Captures new Stage 6 screenshots only.
"""
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from playwright.sync_api import expect


def run(s):
    p=s.page
    assert urlsplit(s.base).hostname in {"127.0.0.1","localhost","::1"}
    p.set_default_timeout(12000)
    inv="/api/nomad-lab/part1/inventory"
    def section():
        p.get_by_role("navigation",name="Основные разделы").get_by_role("button",name="Номерной фонд",exact=True).click()
        calendar=p.locator(".inv-calendar")
        expect(calendar.get_by_role("heading",name="Календарь номерного фонда")).to_be_visible()
        expect(calendar.locator("table.cal-table")).to_be_visible()
        return calendar

    cal=section()
    screen=p.locator(".inv-staff")
    screen.get_by_role("button",name="Перейти к календарю ↓",exact=True).click()
    expect(cal.locator("#calendar-title")).to_be_focused()
    cal.get_by_role("button",name="К поиску номера ↑",exact=True).click()
    expect(screen.locator("#inv-filter-title")).to_be_focused()
    start=date.fromisoformat(cal.locator("#calendar-start").input_value())+timedelta(days=10)
    d=lambda n:(start+timedelta(days=n)).isoformat()
    cal.locator("#calendar-start").fill(d(0))
    cal.locator("#calendar-window").select_option("7")
    expect(cal.locator("table thead th")).to_have_count(8)
    expect(cal.locator("table thead time").first).to_have_attribute("datetime",d(0))
    cal.get_by_role("button",name="Следующий период").click()
    expect(cal.locator("#calendar-start")).to_have_value(d(7))
    expect(cal.locator("table thead time").first).to_have_attribute("datetime",d(7))
    cal.get_by_role("button",name="Предыдущий период").click()
    expect(cal.locator("table thead time").first).to_have_attribute("datetime",d(0))
    cal.locator("#calendar-type").select_option("comfort")
    expect(cal.locator("table tbody tr")).to_have_count(1)

    # A late older read cannot label the new dates/window with old occupancy.
    delayed=[]
    pattern="**/part1/inventory/calendar?*"
    def postpone_30(route):
        q=parse_qs(urlsplit(route.request.url).query)
        if q.get("departure")==[d(30)]:delayed.append(route)
        else:route.continue_()
    p.route(pattern,postpone_30)
    try:
        cal.locator("#calendar-window").select_option("30")
        expect(cal.locator("table")).to_have_count(0)
        for _ in range(20):
            if delayed:break
            p.wait_for_timeout(50)
        assert delayed,"Calendar slow read not intercepted"
        cal.locator("#calendar-window").select_option("7")
        expect(cal.locator("table thead th")).to_have_count(8)
        delayed.pop().continue_()
        p.wait_for_timeout(150)
        expect(cal.locator("table thead th")).to_have_count(8)
    finally:
        for route in delayed:route.abort()
        p.unroute(pattern,postpone_30)

    # Reserve two disjoint periods in the single Comfort room using the original search.
    def hold(first,last):
        screen.get_by_label("Заезд",exact=True).fill(d(first))
        screen.get_by_label("Выезд",exact=True).fill(d(last))
        screen.get_by_label("Гостей в номере",exact=True).fill("2")
        screen.get_by_label("Категория номера",exact=True).select_option("comfort")
        screen.get_by_role("button",name="Проверить наличие",exact=True).click()
        screen.get_by_role("button",name="Удержать на 15 минут: Comfort",exact=True).click()
        with p.expect_response(lambda r:r.url.endswith("/inventory/holds") and r.request.method=="POST") as saved:
            p.get_by_role("dialog",name="Удержать один номер?").get_by_role("button",name="Удержать",exact=True).click()
        assert saved.value.ok,saved.value.text()
        return saved.value.json()["hold"]
    first=hold(0,2)
    second=hold(3,5)
    def row(h):return cal.locator(f'.cal-history-rows li[data-hold-id="{h["id"]}"]')
    expect(row(first)).to_be_visible();expect(row(second)).to_be_visible()
    expect(cal.locator("table td[data-state=held]")).to_have_count(4)
    opener=row(first).get_by_role("button",name="Перенести резерв",exact=True)
    opener.click()
    modal=p.get_by_role("dialog",name="Перенос учебного резерва")
    expect(modal.get_by_role("button",name="Назад",exact=True)).to_be_focused()
    p.keyboard.press("Escape")
    expect(modal).to_have_count(0)
    expect(opener).to_be_focused()
    opener.click()
    expect(modal.locator("#calendar-edit-arrival")).to_have_value(first["arrival"])
    expect(modal.locator("#calendar-edit-departure")).to_have_value(first["departure"])
    expect(modal.locator("#calendar-edit-guests")).to_have_value("2")
    expect(modal.get_by_role("button",name="Подтвердить перенос")).to_be_disabled()

    # Collision leaves the original intact and the entered fields in the dialog.
    modal.locator("#calendar-edit-arrival").fill(d(3))
    modal.locator("#calendar-edit-departure").fill(d(5))
    with p.expect_response(lambda r:r.url.endswith("/inventory/holds") and r.request.method=="POST") as refused:
        modal.get_by_role("button",name="Подтвердить перенос").click()
    assert refused.value.status==409 and refused.value.json()["error"]=="inventory_unavailable",refused.value.text()
    expect(modal.get_by_role("alert")).to_contain_text("исходный резерв не изменён")
    expect(modal.locator("#calendar-edit-arrival")).to_have_value(d(3))
    expect(modal.locator("#calendar-edit-departure")).to_have_value(d(5))
    expect(row(first)).to_have_attribute("data-state","held")

    # Checkout is exclusive: second ends d(5), so the first can move to d(5)..d(6).
    modal.locator("#calendar-edit-departure").fill(d(6))
    modal.locator("#calendar-edit-arrival").fill(d(5))
    with p.expect_response(lambda r:r.url.endswith("/inventory/holds") and r.request.method=="POST") as moved:
        modal.get_by_role("button",name="Подтвердить перенос").click()
    assert moved.value.ok,moved.value.text()
    sent=moved.value.request.post_data_json
    assert sent["action"]=="reschedule" and sent["expected_state"]=="held" and sent["expected_version"]==first["version"]
    replacement=moved.value.json()["hold"]
    assert replacement["id"]!=first["id"] and replacement["replaces_id"]==first["id"]
    assert replacement["expires_at"]==first["expires_at"],"hold TTL was extended"
    expect(modal).to_have_count(0)
    expect(row(replacement)).to_be_visible()
    expect(cal.locator("table td[data-state=held]")).to_have_count(3)
    cal.locator("#calendar-history-filter").select_option("all")
    expect(row(first)).to_have_attribute("data-state","cancelled")
    expect(row(first)).to_contain_text("Перенесён; связана новая запись")
    expect(row(replacement)).to_contain_text("Создан переносом")
    cal.get_by_text("История операций",exact=True).click()
    expect(cal.locator(".cal-event-history li").filter(has_text="Перенос").first).to_be_visible()

    # Confirm the new record and release the other hold from calendar history.
    row(replacement).get_by_role("button",name="Закрепить резерв",exact=True).click()
    p.get_by_role("dialog",name="Закрепить учебный резерв?").get_by_role("button",name="Закрепить резерв",exact=True).click()
    expect(row(replacement)).to_have_attribute("data-state","confirmed")
    row(second).get_by_role("button",name="Снять резерв",exact=True).click()
    p.get_by_role("dialog",name="Снять учебный резерв?").get_by_role("button",name="Снять резерв",exact=True).click()
    expect(row(second)).to_have_attribute("data-state","cancelled")
    expect(cal.locator("table td[data-state=confirmed]")).to_have_count(1)
    expect(cal.locator("table td[data-state=held]")).to_have_count(0)

    # Three locales, real grid, responsive reflow and a normal-list alternative.
    out=Path(__file__).resolve().parent/"checks";out.mkdir(exist_ok=True)
    p.set_viewport_size({"width":1392,"height":900})
    cal.screenshot(path=out/"nomad-calendar-stage6-admin.png",animations="disabled")
    for w in (320,390,768,1392):
        p.set_viewport_size({"width":w,"height":900})
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),("calendar leaked page width",w,p.evaluate("({viewport:innerWidth,doc:document.documentElement.scrollWidth,offenders:[...document.querySelectorAll('body *')].filter(n=>!n.closest('.cal-scroll')&&n.getBoundingClientRect().right>innerWidth+1).slice(0,12).map(n=>[n.tagName,n.className,n.getBoundingClientRect().right])})"))
    p.set_viewport_size({"width":390,"height":844})
    cal.get_by_role("button",name="Список по дням",exact=True).click()
    expect(cal.locator(".cal-day-list article")).to_have_count(7)
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    cal.locator(".cal-day-list").scroll_into_view_if_needed()
    p.screenshot(path=out/"nomad-calendar-stage6-mobile-list.png",animations="disabled")
    cal.get_by_role("button",name="Сетка по ночам",exact=True).click()
    cal.locator("#calendar-window").select_option("30")
    expect(cal.locator("table thead th")).to_have_count(31)
    scroll=cal.locator(".cal-scroll")
    scroll.focus();expect(scroll).to_be_focused();p.keyboard.press("End")
    p.keyboard.press("ArrowRight")
    p.wait_for_timeout(250)
    assert scroll.evaluate("(n)=>n.scrollWidth>n.clientWidth && n.scrollLeft>0"),"calendar does not scroll with keyboard"
    cal.locator("#calendar-window").select_option("14")
    expect(cal.locator("table thead th")).to_have_count(15)
    language=screen.locator(".inv-language select")
    for l,title,button in (("ky","Бөлмөлөрдүн календары","Күндөрдүн тизмеси"),("en","Room inventory calendar","Daily list")):
        language.select_option(l)
        expect(cal.get_by_role("heading",name=title,exact=True)).to_be_visible()
        expect(cal.get_by_role("button",name=button,exact=True)).to_be_enabled()
        expect(cal.locator("#calendar-start")).to_have_value(d(0))
        expect(cal.locator("#calendar-window")).to_have_value("14")
    language.select_option("ru")

    # Employee API + actual rendered workspace expose category totals only.
    p.get_by_role("button",name="Выйти",exact=True).click();s.login("employee")
    cal=section()
    expect(cal.locator(".cal-history")).to_have_count(0)
    expect(cal.get_by_text("Сводные данные по категориям.",exact=False)).to_be_visible()
    expect(cal.locator("table tbody tr")).to_have_count(4)
    assert cal.locator("[data-hold-id]").count()==0
    raw=p.request.get(s.base+inv+"/calendar",params={"arrival":d(0),"departure":d(7)}).json()
    assert not raw["can_manage"] and raw["units"]==raw["history"]==raw["events"]==[]
    assert all("hold_id" not in c for day in raw["days"] for c in day["categories"])
    expect(cal.get_by_role("button",name="Перенести резерв")).to_have_count(0)
    p.set_viewport_size({"width":1366,"height":900})
    cal.screenshot(path=out/"nomad-calendar-stage6-employee.png",animations="disabled")

    # An unconfigured tenant is unknown, not zero inventory.
    p.get_by_role("button",name="Выйти",exact=True).click();s.login("demo")
    p.get_by_label("Организация",exact=True).select_option("steppe-hostel")
    p.get_by_role("navigation",name="Основные разделы").get_by_role("button",name="Номерной фонд",exact=True).click()
    cal=p.locator(".inv-calendar")
    expect(cal.get_by_text("Календарный источник не подключён",exact=True)).to_be_visible()
    expect(cal.locator("table")).to_have_count(0)
    expect(cal.locator(".cal-history")).to_have_count(0)
    print("PASS: half-open calendar 7/14/30 nights, stale-read retirement, real UI hold/reschedule conflict and atomic replacement, original TTL, link/audit, confirm/release, employee aggregation, unknown tenant, RU/KY/EN, keyboard and 320–1392px.",flush=True)

