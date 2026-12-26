"""Inventory acceptance for a fresh local stand with synthetic rooms. No external service."""
from pathlib import Path
from datetime import date, timedelta
from urllib.parse import urlsplit
from playwright.sync_api import expect

def width_ok(page):
    return page.evaluate("Math.max(document.documentElement.scrollWidth - innerWidth, 0)") <= 1

def navigation_while_loading(s):
    """A delayed read must not eat clicks or freeze the newly opened section."""
    p=s.page
    delayed=[]
    url=s.base+"/api/nomad-lab/channels"
    def postpone(route):
        delayed.append(route)
    nav=p.get_by_role("navigation",name="Основные разделы")
    try:
        for width in (320,390,768,1366):
            p.set_viewport_size({"width":width,"height":900})
            p.route(url,postpone)
            nav.get_by_role("button",name="Каналы",exact=True).click()
            expect(p.get_by_role("button",name="Подключить канал",exact=True)).to_be_disabled()
            for _ in range(25):
                if delayed:break
                p.wait_for_timeout(40)
            assert delayed,"Did not intercept the slow read"
            assert width_ok(p),("navigation width",width)
            expect(nav.get_by_role("button",name="Диалоги",exact=True)).to_be_enabled()
            nav.get_by_role("button",name="Диалоги",exact=True).click()
            expect(p.get_by_role("heading",name="Диалоги",exact=True)).to_be_visible()
            expect(p.locator("main fieldset.ax-body")).not_to_have_attribute("disabled","")
            # Fail the retired GET after the new section has fully loaded.
            # It must not pollute the new screen with an unrelated alert.
            delayed.pop().fulfill(status=503,json={"error":"old_read_only","detail":"Отложенная проверка"})
            p.wait_for_timeout(80)
            expect(p.get_by_text("Отложенная проверка",exact=True)).to_have_count(0)
            p.unroute(url,postpone)
    finally:
        for route in delayed:route.abort()
        p.unroute(url,postpone)
        p.set_viewport_size({"width":1366,"height":850})
    print("PASS: stable navigation during slow GET and no stale errors, 320/390/768/1366 px.",flush=True)

def run(s):
    """Call with an authenticated demo admin in an isolated test database."""
    assert urlsplit(s.base).hostname in {"127.0.0.1","localhost","::1"}
    p=s.page
    navigation_while_loading(s)
    p.get_by_role("navigation",name="Основные разделы").get_by_role("button",name="Номерной фонд").click()
    screen=p.get_by_role("article",name="Номерной фонд")
    expect(screen.get_by_text("Учебный фонд",exact=True)).to_be_visible()
    expect(screen.get_by_role("button",name="Удержать на 15 минут:",exact=False).first).to_be_visible()
    # Opening and backing out is a true preview, never an operation.
    opened=screen.get_by_role("button",name="Удержать на 15 минут:",exact=False).first
    opened.click()
    dlg=p.get_by_role("dialog",name="Удержать один номер?")
    expect(dlg.get_by_role("button",name="Назад")).to_be_focused()
    p.keyboard.press("Escape")
    expect(dlg).to_have_count(0)
    # Store the local unit assigned by the back end, not a hand-crafted reference.
    opened.click()
    with p.expect_response(lambda r: r.url.endswith('/part1/inventory/holds') and r.request.method=="POST") as saved:
        p.get_by_role("dialog").get_by_role("button",name="Удержать",exact=True).click()
    assert saved.value.ok, saved.value.text()
    h=saved.value.json()["hold"]
    hold=screen.locator(".inv-holds li").filter(has_text=h["unit"]).filter(has_text="Удерживается")
    expect(hold).to_be_visible()
    hold.get_by_role("button",name="Закрепить",exact=True).click()
    p.get_by_role("dialog").get_by_role("button",name="Закрепить на стенде").click()
    saved_row=screen.locator(".inv-holds li").filter(has_text=h["unit"]).filter(has_text="Закреплён на стенде")
    expect(saved_row).to_be_visible()
    saved_row.get_by_role("button",name="Освободить",exact=True).click()
    p.get_by_role("dialog").get_by_role("button",name="Освободить на стенде").click()
    expect(screen.get_by_text("Учебное удержание снято.",exact=True)).to_be_visible()
    for w in (320,390,768,1392):
        p.set_viewport_size({"width":w,"height":900})
        assert width_ok(p), ("operator width",w)
    out=Path(__file__).resolve().parent/"checks"
    out.mkdir(exist_ok=True)
    p.evaluate("window.scrollTo(0,0)")
    p.screenshot(path=out/"nomad-inventory-desktop.png",animations="disabled",full_page=True)
    arrival=screen.get_by_label("Заезд",exact=True).input_value()
    departure=screen.get_by_label("Выезд",exact=True)
    old=departure.input_value()
    departure.fill(arrival)
    expect(screen.get_by_text("Учебный фонд",exact=True)).to_have_count(0)
    screen.get_by_role("button",name="Проверить наличие").click()
    expect(departure).to_be_focused()
    expect(screen.get_by_role("alert")).to_contain_text("позже")
    departure.fill(old)
    # Capacity and missing inventory are different outcomes, neither is a live booking.
    screen.get_by_label("Категория номера").select_option("comfort")
    screen.get_by_label("Гостей в номере").fill("8")
    screen.get_by_role("button",name="Проверить наличие").click()
    expect(screen.get_by_text("Не вмещает всех гостей",exact=True)).to_be_visible()
    expect(screen.get_by_role("button",name="Удержать на 15 минут:",exact=False)).to_have_count(0)
    future=date.fromisoformat(arrival)+timedelta(days=370)
    screen.get_by_label("Заезд",exact=True).fill(future.isoformat())
    departure.fill((future+timedelta(days=1)).isoformat())
    screen.get_by_role("button",name="Проверить наличие").click()
    expect(screen.get_by_role("heading",name="Наличие неизвестно")).to_be_visible()
    expect(screen.get_by_text("Источник покрывает",exact=False)).to_be_visible()
    target=p.context.browser.new_context(locale="ru-RU",viewport={"width":390,"height":844})
    try:
        guest=target.new_page()
        posted=[]
        guest.on("request",lambda req:posted.append(urlsplit(req.url).path) if req.method=='POST' else None)
        guest.goto(s.base+'/part1/chat.html?org=nomad-lab&profile=hotel')
        guest.locator(".inv-public summary").click()
        public=guest.locator(".inv-public")
        assert posted==[]
        public.get_by_role("button",name="Проверить по фонду").click()
        expect(public.locator(".inv-answer h3")).to_have_text("Есть подходящие номера")
        expect(public.get_by_text("Учебный источник",exact=True)).to_be_visible()
        public.get_by_role("button",name="Своими словами").click()
        public.get_by_label("Ваш вопрос").fill("Есть ли свободный номер?")
        public.get_by_role("button",name="Проверить по фонду").click()
        expect(public.locator(".inv-answer h3")).to_have_text("Нужно уточнение")
        for w in (320,390,768,1392):
            guest.set_viewport_size({"width":w,"height":844})
            assert width_ok(guest), ("guest width",w)
        guest.set_viewport_size({"width":390,"height":844})
        guest.evaluate("window.scrollTo(0,0)")
        guest.screenshot(path=out/"nomad-inventory-guest-mobile.png",full_page=True,animations="disabled")
        assert posted and all(path.endswith('/part1/availability/ask') for path in posted),posted
        for org,profile in (("steppe-hostel","hotel"),("nomad-lab","sport")):
            guest.goto(f"{s.base}/part1/chat.html?org={org}&profile={profile}")
            expect(guest.locator("#wc-chat-title")).to_be_visible()
            expect(guest.locator(".inv-public")).to_have_count(0)
    finally:
        target.close()
    p.get_by_label("Организация",exact=True).select_option("steppe-hostel")
    p.get_by_role("navigation",name="Основные разделы").get_by_role("button",name="Номерной фонд").click()
    expect(p.get_by_role("heading",name="Наличие неизвестно")).to_be_visible()
    expect(p.get_by_text("Нет источника",exact=True)).to_be_visible()
    expect(p.get_by_role("button",name="Удержать на 15 минут:",exact=False)).to_have_count(0)
    print("PASS: operator dates, focus, local hold/confirm/cancel, capacity and unknown; guest read-only dates/question; tenant isolation and 320–1392px.",flush=True)

