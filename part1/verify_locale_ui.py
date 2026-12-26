"""Independent end-to-end global locale smoke on disposable stand only; no provider wire calls.
Entry: run_locale(s) inside existing verify. Standalone: python -B verify_locale_ui.py.
"""
from datetime import date,timedelta
import json
import os
from pathlib import Path
import secrets
from threading import Thread
from unittest.mock import patch
from uuid import uuid4
from playwright.sync_api import expect

ROOT=Path(__file__).resolve().parent
KEY="axon.locale.v1"
PAGES=(
 ("Диалоги","Только непрочитанные","checkbox"),
 ("Заявки","Новое обращение","button"),
 ("Клиенты","Поиск клиента","input"),
 ("Номерной фонд","Проверить наличие","inventory"),
 ("Сводка","Обновить сводку","button"),
 ("Бизнес-процесс","Пошаговый мастер","button"),
 ("Путь гостя","Получить расчёт","button"),
 ("Каналы","Подключить канал","button"),
 ("Команда","Пригласить участника","form"),
)

def dictionary():
    d={}
    for name in ("core","editor","channels","workflows"):
        body=(ROOT/"src"/"i18n"/(name+".ts")).read_text("utf-8")
        # The exported object is ordinary JSON.
        p=body.find("{")
        d.update(json.JSONDecoder().raw_decode(body[p:])[0])
    return d

def run_locale(s):
    from verify_p6 import ModelOnly
    import stand_channels
    from verify_live_webchat import WireBoundary
    p=s.page;p.set_default_timeout(12000)
    d=dictionary();errors=[]
    shots=ROOT/"checks" if os.getenv("PART1_LOCALE_SHOTS")=="1" else None
    if shots:shots.mkdir(exist_ok=True)
    p.on("pageerror",lambda err:errors.append(type(err).__name__))
    def tr(ru,lang):
        return ru if lang=="ru" else d[ru][0 if lang=="ky" else 1]
    def picker(page=p):
        return page.locator(".ax-locale select").first
    def change(lang,page=p):
        picker(page).select_option(lang)
        expect(page.locator("html")).to_have_attribute("lang",lang)
        assert page.evaluate("localStorage.getItem('axon.locale.v1')")==lang
    def nav(ru,lang):
        p.locator(".ax-nav").get_by_role("button",name=tr(ru,lang),exact=True).click()
        expect(p.get_by_role("heading",level=1,name=tr(ru,lang),exact=True)).to_be_visible()
    def overflow(page):
        return page.evaluate("Math.max(0,document.documentElement.scrollWidth-innerWidth)")
    expect(p.locator("html")).to_have_attribute("lang","ru")
    expect(picker()).to_have_value("ru")
    p.get_by_label("Профиль",exact=True).select_option("hotel")
    # Create synthetic authored data equal to a translatable UI key. Never translate a client's name.
    name="Заявки"
    created=s.post("part1/intake",{"profile":"hotel","customer":{"name":name},"source":"phone",
            "facts":{},"comment":"Локальный синтетический тест языка","event_id":str(uuid4())})
    assert created.status==200,created.status
    # Do not change staff or guest records when merely switching interface language.
    for lang in ("en","ky"):
        change(lang)
        for ru,ctl,mode in PAGES:
            nav(ru,lang)
            if mode=="input":expect(p.get_by_label(tr(ctl,lang),exact=True)).to_be_visible()
            elif mode=="form":expect(p.get_by_role("form",name=tr(ctl,lang),exact=True)).to_be_visible()
            elif mode=="checkbox":expect(p.get_by_role("checkbox",name=tr(ctl,lang),exact=True)).to_be_visible()
            elif mode=="inventory":expect(p.locator("#staff-inv-search")).to_have_text(
                "Check availability" if lang=="en" else "Бош орундарды текшерүү",timeout=15000)
            else:expect(p.get_by_role("button",name=tr(ctl,lang),exact=True).first).to_be_visible()
            assert "Nomad Lab" in p.locator(".ax-topbar").inner_text()
            if ru=="Диалоги":
                expect(p.get_by_text("A staff member accepted the conversation." if lang=="en" else
                                     "Кызматкер диалогду кабыл алды.",exact=True)).to_be_visible()
            if shots and (lang,ru) in (("en","Диалоги"),("ky","Номерной фонд"),("ky","Заявки")):
                if ru=="Диалоги":
                    expect(p.get_by_text(tr("Загружаем диалоги…",lang),exact=True)).to_have_count(0)
                if ru=="Заявки":
                    expect(p.locator("main fieldset.ax-body")).not_to_have_attribute("disabled","")
                suffix="ky-requests" if (lang,ru)==("ky","Заявки") else lang
                p.screenshot(path=shots/f"stage4-crm-{suffix}.png",animations="disabled",full_page=True)
            if ru=="Клиенты":
                expect(p.locator("main").get_by_text(name,exact=True).first).to_be_visible()
        # Section picker should support keyboard entry and return focus when dismissed.
        opener=p.get_by_role("button",name=tr("Найти раздел",lang),exact=True)
        opener.click(); dialog=p.get_by_role("dialog")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role("searchbox")).to_be_focused()
        p.keyboard.press("Escape");expect(dialog).not_to_be_visible();expect(opener).to_be_focused()
    # Switching languages never reinitializes an unsent inventory request or guest intake form.
    nav("Номерной фонд","ky")
    arrival=p.locator("main input[type=date]").first
    departure=p.locator("main input[type=date]").nth(1)
    day=date.today()+timedelta(days=18)
    arrival.fill(day.isoformat());departure.fill((day+timedelta(days=2)).isoformat())
    change("en")
    expect(arrival).to_have_value(day.isoformat());expect(departure).to_have_value((day+timedelta(days=2)).isoformat())
    nav("Клиенты","en")
    search=p.get_by_label(tr("Поиск клиента","en"),exact=True)
    search.fill("Локальный поиск")
    change("ky");expect(p.get_by_label(tr("Поиск клиента","ky"),exact=True)).to_have_value("Локальный поиск")
    p.reload()
    expect(picker()).to_have_value("ky");expect(p.locator("html")).to_have_attribute("lang","ky")
    # Existing guest on the same origin should synchronize locale via storage, not reload or send data.
    tenant_id=s.owner_sql("SELECT id FROM axon_organization WHERE slug='nomad-lab'")[0][0]
    guard=WireBoundary(0)
    with guard.guard(),ModelOnly(tenant_id),patch.dict(stand_channels.MODEL_RUNTIME,{"provider":"gemini","model":"synthetic-local","budget":None}):
        guest=p.context.new_page()
        try:
            guest_errors=[];guest.on("pageerror",lambda e:guest_errors.append(type(e).__name__))
            guest.goto(s.base+"/part1/chat.html?org=nomad-lab&profile=hotel")
            expect(guest.locator("html")).to_have_attribute("lang","ky")
            # Do not send guest data, use composer draft as proof the component stays mounted.
            # In offline guide-only mode no composer is expected; normal mode must expose it.
            offline=os.getenv("LAB_NO_INTEGRATIONS")=="1"
            if not offline:
                draft=guest.locator("#wc-text")
                expect(draft).to_be_visible();draft.fill("Заявки")
            change("en")
            expect(guest.locator("html")).to_have_attribute("lang","en")
            if not offline:
                expect(guest.locator("#wc-text")).to_have_value("Заявки")
                # The guest's public metadata must mark the configured mock path honestly.
                cap=guest.request.get(s.base+"/api/nomad-lab/part1/web-chat?profile=hotel&include=property").json()
                assert cap["provider"]=="configured" and cap["chatMode"]=="normal", (cap.get("provider"),cap.get("chatMode"))
                assert cap.get("providerName")=="gemini"
                if shots:
                    guest.locator("#wc-text").fill("")
                    guest.set_viewport_size({"width":390,"height":850})
                    guest.screenshot(path=shots/"stage4-guest-en.png",animations="disabled",full_page=True)
                    guest.locator("#wc-text").fill("Заявки")
                    guest.set_viewport_size({"width":1366,"height":850})
            # Default vs authored greeting: change only synthetic local channel config.
            greeting=guest.locator(".wc-bubble").first
            if not offline:
                default_en=greeting.inner_text()
                assert not any(("Здравствуйте" in default_en,"Добро пожаловать" in default_en)), "default greeting remains Russian"
                channel=s.post("channels",{"provider":"telegram","account":"7000000099","profile":"hotel"})
                assert channel.status==200,channel.status
                authored="Заявки. Я ИИ-ассистент {организация}."
                saved=s.post(f"part1/channels/{channel.json()['id']}/greeting",{"text":authored})
                assert saved.status==200,saved.status
                guest.reload();expect(guest.locator(".wc-bubble").first).to_contain_text("Заявки. Я ИИ-ассистент Nomad Lab.")
                change("ky");expect(guest.locator("html")).to_have_attribute("lang","ky")
                expect(guest.locator(".wc-bubble").first).to_contain_text("Заявки. Я ИИ-ассистент Nomad Lab.")
            for width in (320,390,768):
                guest.set_viewport_size({"width":width,"height":850})
                assert overflow(guest)<=1,("guest",width,overflow(guest))
            assert not guest_errors,guest_errors
        finally:guest.close()
    # Mobile staff navigation, inventory and focus with the independent language toggle.
    for lang in ("en","ky"):
        change(lang)
        for width in (320,390,768):
            p.set_viewport_size({"width":width,"height":850})
            nav("Диалоги",lang);assert overflow(p)<=1,("conversations",lang,width,overflow(p))
            nav("Номерной фонд",lang);assert overflow(p)<=1,("inventory",lang,width,overflow(p))
    p.set_viewport_size({"width":1366,"height":850});change("ru")
    nav("Заявки","ru");expect(p.get_by_role("button",name="Новое обращение",exact=True)).to_be_visible()
    assert not errors,errors
    assert guard.records==[]
    print("PASS locale: RU defaults, EN/KY 9 staff routes/semantic controls, authored client name, unsent state, "
          "reload, cross-tab guest locale, default/authored greeting, mock capability, keyboard focus, 320/390/768px, no network.")

def main():
    from playwright.sync_api import sync_playwright
    from django.db import connections
    from verify_flows import Stand
    import stand
    from tools import local
    from verify_live_webchat import executable
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        app=stand.initialize(owner,pin)
        with stand.browser_server(app) as http:
            thread=Thread(target=http.serve_forever,daemon=True);thread.start()
            base=f"http://127.0.0.1:{http.server_port}";url=base+"/part1/"
            try:
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=executable(),headless=True)
                    context=browser.new_context(viewport={"width":1366,"height":850},locale="ru-RU")
                    context.route("**/*",lambda route:route.continue_() if route.request.url.startswith(base+"/") else route.abort())
                    page=context.new_page();page.goto(url)
                    expect(page.locator("html")).to_have_attribute("lang","ru")
                    expect(page.get_by_role("button",name="Войти",exact=True)).to_be_visible()
                    page.locator(".ax-locale select").first.select_option("en")
                    expect(page.get_by_role("button",name="Sign in",exact=True)).to_be_visible()
                    page.locator(".ax-locale select").first.select_option("ky")
                    expect(page.get_by_role("button",name="Кирүү",exact=True)).to_be_visible()
                    page.locator(".ax-locale select").first.select_option("ru")
                    def login(name):
                        page.locator("input[name=username]").fill(name)
                        page.locator("input[name=password]").fill(pin)
                        page.get_by_role("button",name="Войти",exact=True).click()
                    def post(path,body):
                        token=next(c["value"] for c in context.cookies() if c["name"]=="axon_part1_csrf")
                        return page.request.post(base+"/api/nomad-lab/"+path,data=body,headers={"X-CSRFToken":token})
                    def owner_sql(q):
                        with local.connect(owner) as db:return db.execute(q).fetchall()
                    login("demo");expect(page.locator(".ax-nav")).to_be_visible()
                    s=Stand(page=page,context=context,url=url,api_url=base+"/api/nomad-lab/",base=base,post=post,
                            click=lambda txt:page.get_by_role("button",name=txt,exact=True).click(),
                            has=lambda txt:expect(page.get_by_text(txt).first).to_be_visible(),login=login,owner_sql=owner_sql,channel_id="")
                    try:run_locale(s)
                    finally:browser.close()
            finally:http.shutdown();thread.join(timeout=10);connections.close_all()
if __name__=="__main__":main()
