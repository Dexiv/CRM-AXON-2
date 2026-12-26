"""Exact reported holiday-quote reproduction, real browser and disposable database.
No live model provider, external channel, hotel booking or actual visitor.
"""
from datetime import date,timedelta
import os
from uuid import uuid4
from playwright.sync_api import expect
from verify_live_webchat import WireBoundary
from verify_p6 import ModelOnly

START="2026-12-29"
END="2027-01-02"

def select_case(panel,staff=False):
    panel.get_by_label("Заезд",exact=True).fill(START)
    panel.get_by_label("Выезд",exact=True).fill(END)
    panel.locator("select").first.select_option("Double")
    panel.get_by_label("Взрослых · один номер" if staff else "Взрослых",exact=True).fill("4")
    children=panel.get_by_label("Возраст детей",exact=True)
    children.fill("")
    return children

def verify_fields(panel,staff=False):
    expect(panel.get_by_label("Заезд",exact=True)).to_have_value(START)
    expect(panel.get_by_label("Выезд",exact=True)).to_have_value(END)
    expect(panel.locator("select").first).to_have_value("Double")
    expect(panel.get_by_label("Взрослых · один номер" if staff else "Взрослых",exact=True)).to_have_value("4")
    expect(panel.get_by_label("Возраст детей",exact=True)).to_have_value("")

def is_chat_action(response,action):
    if response.request.method!="POST":return False
    try:return response.request.post_data_json.get("action")==action
    except (ValueError,AttributeError):return False

def run_quote_ux(s):
    global START,END
    # Exact dates while still valid; a future run uses an equivalent four-night
    # Double capacity case. verify_holiday_policy.py always locks the historic clock.
    START,END="2026-12-29","2027-01-02"
    if date.today()>date.fromisoformat(START):
        START=(date.today()+timedelta(days=3)).isoformat()
        END=(date.today()+timedelta(days=7)).isoformat()
        print("Historical UI dates expired; equivalent future four-night capacity case:",START,END)
    p=s.page;p.set_default_timeout(15000)
    assert p.evaluate("localStorage.getItem('axon.locale.v1')") in (None,"ru")
    tenant_id=s.owner_sql("SELECT id FROM axon_organization WHERE slug='nomad-lab'")[0][0]
    before_submission=s.owner_sql("SELECT count(*) FROM axon_submission")[0][0]
    before_holds=s.owner_sql("SELECT count(*) FROM axon_inventoryhold")[0][0]
    # Staff's educational intake form.
    p.locator(".ax-nav").get_by_role("button",name="Путь гостя",exact=True).click()
    panel=p.locator("main form.panel").first
    select_case(panel,staff=True)
    with p.expect_response(lambda r:is_chat_action(r,"quote"),timeout=20000) as quoted:
        panel.get_by_role("button",name="Получить расчёт",exact=True).click()
    quote_response=quoted.value.json()
    assert quote_response.get("reason")=="capacity_mismatch" and quote_response.get("offer") is None,quote_response.get("reason")
    guidance=p.locator(".quote-guidance").first
    expect(guidance).to_be_visible()
    expect(guidance).to_contain_text("Номер не подходит для указанного числа гостей")
    verify_fields(panel,staff=True)
    expect(guidance.locator(".quote-guidance-notice")).to_have_attribute("role","status")
    expect(p.locator(".ax-error")).to_have_count(0)
    assert p.get_by_role("button",name="Получить расчёт",exact=True).is_enabled()

    # Production-like normal guest webchat. Synthetic opening, fake model transport.
    # A fresh browser visitor has no staff session. Only read-only requests may reach
    # the model adapter; independent wire guard = zero.
    offline=os.getenv("LAB_NO_INTEGRATIONS")=="1"
    if offline:
        # The independent guide route must still be usable without live provider.
        guest=p.context.browser.new_context(viewport={"width":390,"height":844},locale="ru-RU")
        try:
            web=guest.new_page();web.goto(s.base+"/part1/chat.html?org=nomad-lab&profile=hotel")
            web.get_by_role("button",name="Задать вопрос локальному помощнику").click()
            expect(web.locator("#inv-question")).to_be_visible()
            expect(web.locator("#wc-send")).to_have_count(0)
            posted=[];web.on("request",lambda r:posted.append(r.url) if r.method=="POST" else None)
            web.locator("#inv-question").fill(f"Есть ли свободный Standard Double с {START} по {END} для 4 взрослых без новогоднего пакета?")
            with web.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/availability/ask"),timeout=20000) as checked:
                web.locator(".inv-public").get_by_role("button",name="Проверить по фонду",exact=True).click()
            data=checked.value.json();detail=data["details"]
            assert data["decision"]=="unavailable" and detail["guests"]==4 and detail["category"]=="standard_double"
            assert (detail["arrival"],detail["departure"],detail["rate_preference"])==(START,END,"standard")
            assert all(r.endswith("/availability/ask") for r in posted) and posted
            assert not any(q["options"] for q in detail["quotes"])
        finally:guest.close()
        assert s.owner_sql("SELECT count(*) FROM axon_submission")[0][0]==before_submission
        assert s.owner_sql("SELECT count(*) FROM axon_inventoryhold")[0][0]==before_holds
        print("PASS: exact staff quote guidance and independent offline local no-package question only via read-only endpoint; no external model.")
        return
    with WireBoundary(0).guard(),ModelOnly(tenant_id):
        guest=p.context.browser.new_context(viewport={"width":390,"height":844},locale="ru-RU")
        try:
            web=guest.new_page();web.set_default_timeout(15000)
            guest.route("**/*",lambda r:r.continue_() if r.request.url.startswith(s.base+"/") else r.abort())
            web.goto(s.base+"/part1/chat.html?org=nomad-lab&profile=hotel")
            text=web.locator("#wc-text");expect(text).to_be_visible()
            text.fill("Здравствуйте, хочу номер на двоих")
            with web.expect_response(lambda r:is_chat_action(r,"message"),timeout=20000) as got:
                web.locator("#wc-send").click()
            assert got.value.status==200,got.value.status
            opener=web.get_by_role("button",name="Рассчитать стоимость и оформить заявку",exact=True)
            opener.click();card=web.get_by_role("form",name="Расчёт заявки")
            select_case(card)
            with web.expect_response(lambda r:is_chat_action(r,"quote"),timeout=20000) as got:
                card.get_by_role("button",name="Рассчитать",exact=True).click()
            reply=got.value.json()
            assert reply.get("reason")=="capacity_mismatch" and reply.get("offer") is None and reply.get("mode")=="auto",reply.get("reason")
            guidance=web.locator(".quote-guidance").first
            expect(guidance).to_be_visible()
            expect(guidance).to_contain_text("Номер не подходит для указанного числа гостей")
            expect(guidance.locator(".quote-guidance-notice")).to_have_attribute("role","status")
            verify_fields(card)
            expect(web.get_by_role("form",name="Подтверждение заявки")).to_have_count(0)
            expect(web.locator("#wc-text")).to_be_enabled()
            # Current read-only check preserves all inputs and can expose same-date Family.
            with web.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/availability/ask"),timeout=20000) as checked:
                guidance.get_by_role("button",name="Проверить варианты на эти даты",exact=True).click()
            data=checked.value.json()
            assert data["decision"]=="unavailable" and data["details"]["guests"]==4
            assert data["details"]["arrival"]==START and data["details"]["departure"]==END
            assert data["details"]["category"]=="standard_double"
            # Exact fixture has Family available. Future equivalent case may land on its
            # synthetic block; never force an alternative the authoritative ledger rejects.
            if START=="2026-12-29":
                assert any(a["category"]=="family" and a["arrival"]==START and a["departure"]==END and a["guests"]==4
                           for a in data["details"]["alternatives"])
            # The explanatory action must not send a message or silently rewrite the form.
            writes=[]
            web.on("request",lambda r:writes.append(r.url) if r.method=="POST" else None)
            ask=guidance.get_by_role("button",name="Задать вопрос в чате",exact=True)
            ask.click();expect(text).to_be_focused()
            expect(text).not_to_have_value("")
            assert not writes
            verify_fields(card)
            # An ordinary follow-up about excluding a package is still a chat message.
            text.fill("Можно ли просто номер без новогоднего пакета?")
            expect(web.locator("#wc-send")).to_be_enabled()
            with web.expect_response(lambda r:is_chat_action(r,"message"),timeout=20000) as answered:
                web.locator("#wc-send").click()
            assert answered.value.status==200,answered.value.status
            detail=answered.value.json()["availability"]["details"]
            assert (detail["arrival"],detail["departure"],detail["guests"],detail["category"],detail["rate_preference"])==(START,END,4,"standard_double","standard")
            assert detail["availability_reason"]=="capacity" and not any(q["options"] for q in detail["quotes"])
            assert web.locator("#wc-text").is_enabled()
            for width in (320,390,768):
                web.set_viewport_size({"width":width,"height":860})
                assert web.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),width
        finally:guest.close()
    assert s.owner_sql("SELECT count(*) FROM axon_submission")[0][0]==before_submission
    assert s.owner_sql("SELECT count(*) FROM axon_inventoryhold")[0][0]==before_holds
    print(f"PASS: {START}–{END} Double four adults no children, structured non-red guidance, form preserved, "
          "guest question draft not sent automatically, real browser follow-up available, no booking/submission, 320–768px, zero external calls.")

def main():
    import sys
    import secrets
    from threading import Thread
    from django.db import connections
    from playwright.sync_api import sync_playwright
    from verify_flows import Stand
    from verify_live_webchat import executable
    import stand
    from tools import local
    if "--offline" in sys.argv:os.environ["LAB_NO_INTEGRATIONS"]="1"
    else:os.environ["LAB_WEB_ONLY"]="1"
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        app=stand.initialize(owner,pin)
        with stand.browser_server(app) as http:
            thread=Thread(target=http.serve_forever,daemon=True);thread.start()
            base=f"http://127.0.0.1:{http.server_port}";url=base+"/part1/"
            try:
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=executable(),headless=True)
                    ctx=browser.new_context(viewport={"width":1366,"height":850},locale="ru-RU")
                    ctx.route("**/*",lambda route:route.continue_() if route.request.url.startswith(base+"/") else route.abort())
                    page=ctx.new_page(); page.goto(url)
                    def login(name):
                        page.locator("input[name=username]").fill(name)
                        page.locator("input[name=password]").fill(pin)
                        page.get_by_role("button",name="Войти",exact=True).click()
                    def post(path,body):
                        token=next(c["value"] for c in ctx.cookies() if c["name"]=="axon_part1_csrf")
                        return page.request.post(base+"/api/nomad-lab/"+path,data=body,headers={"X-CSRFToken":token})
                    def owner_sql(q):
                        with local.connect(owner) as db:return db.execute(q).fetchall()
                    login("demo");expect(page.locator(".ax-nav")).to_be_visible()
                    s=Stand(page=page,context=ctx,url=url,api_url=base+"/api/nomad-lab/",base=base,post=post,
                            click=lambda txt:page.get_by_role("button",name=txt,exact=True).click(),
                            has=lambda txt:expect(page.get_by_text(txt).first).to_be_visible(),login=login,owner_sql=owner_sql,channel_id="")
                    try:run_quote_ux(s)
                    finally:browser.close()
            finally:http.shutdown();thread.join(timeout=10);connections.close_all()

if __name__=="__main__":main()

