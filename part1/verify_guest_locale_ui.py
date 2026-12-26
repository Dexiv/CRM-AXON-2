"""Browser smoke for shared locale and provider disclosure, against a private static build.

Pass an isolated Vite outDir built with --base=/part1/ and an optional screenshot dir.
All requests are intercepted with synthetic responses. No live API/model or CRM data.
"""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlparse


def verify(build, screenshots):
    from playwright.sync_api import sync_playwright, expect
    root=Path(build).resolve()
    assert root.name=="part1" and (root/"chat.html").is_file()
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self,*args):
            pass
    server=ThreadingHTTPServer(("127.0.0.1",0),partial(Quiet,directory=str(root.parent)))
    worker=Thread(target=server.serve_forever,daemon=True)
    worker.start()
    try:
        with sync_playwright() as p:
            candidates=[Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")]
            exe=next((str(x) for x in candidates if x.is_file()),None)
            browser=p.chromium.launch(headless=True,**({"executable_path":exe} if exe else {}))
            ctx=browser.new_context(viewport={"width":390,"height":844})
            provider={"chatMode":"normal","provider":"unavailable","providerName":None}
            messages=[]
            pending=[]
            guide={"id":"nomad-camp","name":"Nomad Camp","scope":"demo","reviewed":"2026-12-26",
                   "source":"https://nomadcamp.kg/hotel","contact":{"phone":"+996 553 773 333",
                   "email":"info@nomadcamp.kg","address":"Кажы-Сай"},"sections":[{"id":"sport","title":"Спорт",
                   "body":"В комплексе крытый 25-метровый бассейн на шесть дорожек, зал и татами. На территории также играют в падел и футбол.",
                   "source":"https://nomadcamp.kg/sport"}]}
            def handle(route):
                request=route.request
                path=urlparse(request.url).path
                if path=="/api/csrf":
                    return route.fulfill(json={"csrf":"synthetic"})
                if path.endswith("/part1/web-chat"):
                    return route.fulfill(json={"text":"Добро пожаловать!", "greetings":{"ru":"Добро пожаловать!","en":"Welcome!","ky":"Кош келиңиз!"}, "property":guide, **provider})
                if path.endswith("/chats"):
                    assert request.method=="POST"
                    return route.fulfill(json={"id":"11111111-1111-4111-8111-111111111111",
                        "case_id":"22222222-2222-4222-8222-222222222222","version":1,"token":"mock-token",
                        "stage":"intake","mode":"auto","fields":[]})
                if path.endswith("/chats/11111111-1111-4111-8111-111111111111"):
                    if request.method=="POST":
                        data=request.post_data_json
                        pending.append(data)
                        if data["action"]=="message":
                            messages.extend([{"seq":len(messages)+1,"author":"client","body":data["text"],
                                "created_at":"2026-12-26T10:00:00Z"},
                                {"seq":len(messages)+2,"author":"assistant","body":"Учебный ответ.",
                                 "created_at":"2026-12-26T10:00:00Z"}])
                        return route.fulfill(json={"mode":"auto"})
                    return route.fulfill(json={"mode":"auto","stage":"intake","interpreting":False,
                        "closed_at":None,"offer":None,"fields":{},"messages":messages})
                route.fulfill(status=404,json={"error":"not_found"})
            ctx.route("**/api/**",handle)
            page=ctx.new_page()
            url=f"http://127.0.0.1:{server.server_port}/part1/chat.html?org=nomad-lab&profile=hotel"
            page.goto(url)
            expect(page.get_by_text("Модель не настроена",exact=False)).to_be_visible()
            expect(page.get_by_role("textbox",name="Сообщение",exact=True)).to_be_enabled()
            page.get_by_label("Язык интерфейса",exact=True).select_option("en")
            expect(page.get_by_role("heading",name="Online chat · hotel")).to_be_visible()
            expect(page.get_by_role("button",name="Send message")).to_be_visible()
            expect(page.locator(".wc-log")).to_contain_text("Welcome!")
            expect(page.get_by_text("A model is not configured",exact=False)).to_be_visible()
            page.locator(".inv-public summary").click()
            expect(page.locator(".inv-public").get_by_label("Availability language")).to_have_value("en")
            page.get_by_role("textbox",name="Message",exact=True).fill("My original message")
            page.get_by_role("button",name="Send message").click()
            expect(page.locator(".wc-log")).to_contain_text("My original message")
            expect(page.locator(".wc-log")).to_contain_text("Учебный ответ.")
            expect(page.get_by_role("button",name="Calculate price and submit a request")).to_be_visible()
            page.get_by_role("button",name="Calculate price and submit a request").click()
            expect(page.get_by_role("form",name="Request estimate").get_by_label("Check-in",exact=True)).to_be_visible()
            ctx2=ctx.new_page()
            ctx2.goto(url)
            expect(ctx2.get_by_label("Interface language")).to_have_value("en")
            ctx2.get_by_label("Interface language").select_option("ky")
            expect(page.get_by_label("Интерфейс тили")).to_have_value("ky")
            expect(page.get_by_role("button",name="Билдирүү жөнөтүү")).to_be_visible()
            expect(page.locator(".wc-log")).to_contain_text("Кош келиңиз!")
            expect(page.locator(".wc-log")).to_contain_text("My original message")
            assert len(pending)==1
            provider.update(chatMode="guide-only",provider="offline",providerName=None)
            ctx2.reload()
            expect(ctx2.get_by_label("Интерфейс тили")).to_have_value("ky")
            expect(ctx2.get_by_text("Маалымдама ИИсиз иштейт",exact=False)).to_be_visible()
            expect(ctx2.locator("#wc-text")).to_have_count(0)
            ctx2.get_by_label("Интерфейс тили").select_option("en")
            ctx2.get_by_role("searchbox").fill("pool")
            expect(ctx2.get_by_text("Topics found: 1")).to_be_visible()
            if screenshots:
                dest=Path(screenshots)
                dest.mkdir(parents=True,exist_ok=True)
                ctx2.screenshot(path=str(dest/"guest-guide-en.png"),full_page=True)
            provider.update(chatMode="normal",provider="configured",providerName="gemini")
            ctx2.reload()
            expect(ctx2.get_by_text("Free conversation with Gemini is configured.",exact=False)).to_be_visible()
            expect(ctx2.get_by_role("textbox",name="Message",exact=True)).to_be_visible()
            if screenshots:
                ctx2.set_viewport_size({"width":1280,"height":900})
                ctx2.screenshot(path=str(dest/"guest-chat-en.png"),full_page=True)
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
    print("PASS: normal/offline/provider configured states, cross-tab shared locale, original history, form and guide lookup")


if __name__=="__main__":
    arg=argparse.ArgumentParser()
    arg.add_argument("build")
    arg.add_argument("--screenshots")
    options=arg.parse_args()
    verify(options.build,options.screenshots)
