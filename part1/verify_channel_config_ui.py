"""Actual browser acceptance: optimistic conflict resolution without losing a draft.

Use a separately built part1 directory and disposable PostgreSQL. No Telegram/model.
"""
import argparse
import secrets
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import stand
from tools import local


def run_ui(url,pin,screenshot=None):
    from playwright.sync_api import sync_playwright, expect
    with sync_playwright() as pw:
        chrome=next((str(p) for p in [Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")] if p.is_file()),None)
        browser=pw.chromium.launch(headless=True,**({"executable_path":chrome} if chrome else {}))
        ctx=browser.new_context(viewport={"width":1366,"height":900},locale="ru-RU")
        page=ctx.new_page()
        page.set_default_timeout(6500)
        errors=[]
        writes=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.on("request",lambda r:writes.append((r.url,r.post_data_json)) if r.method=="POST" and "/channels/" in r.url else None)
        page.goto(url)
        page.locator("input[name=username]").fill("demo")
        page.locator("input[name=password]").fill(pin)
        page.get_by_role("button",name="Войти",exact=True).click()
        page.get_by_role("button",name="Каналы",exact=True).click()
        expect(page.get_by_role("heading",name="Каналы",exact=True)).to_be_visible()
        page.get_by_label("Провайдер").select_option("telegram")
        page.get_by_label("Аккаунт",exact=True).fill("12349876")
        page.get_by_role("button",name="Подключить канал",exact=True).click()
        card=page.get_by_role("region",name="Канал telegram 12349876")
        bot=page.get_by_role("region",name="Telegram-бот 12349876")
        expect(card).to_be_visible()
        box=card.get_by_label("Окно сборки сообщений, с")
        box.fill("3")
        topics=card.get_by_label("Сообщения на разбор администратору")
        topics.check()
        save=card.get_by_role("button",name="Сохранить настройки",exact=True)
        base=url.split("/part1/")[0]+"/api/nomad-lab"
        def current():
            return next(c for c in page.request.get(base+"/channels").json()["channels"] if c["account"]=="12349876")
        original=current()
        address=base+"/channels/"+original["id"]
        greeting_url=base+"/part1/channels/"+original["id"]+"/greeting"
        csrf=next(c["value"] for c in ctx.cookies() if c["name"]=="axon_part1_csrf")
        def post(address,payload):
            r=page.request.post(address,data=payload,headers={"X-CSRFToken":csrf})
            assert r.ok,r.text()
            return r.json()
        def edit_config(**fields):
            latest=current()
            return post(address,{"enabled":False,"expected_revision":latest["revision"],**fields})

        # Competing edit between actual initial render and POST.
        latest=edit_config(collect_seconds=5,guest_choices=True)
        save.click()
        expect(card.get_by_role("alert")).to_contain_text("Черновик не потерян")
        expect(box).to_have_value("3")
        expect(topics).to_be_checked()
        expect(save).to_be_disabled()
        expect(card).to_contain_text("Актуальная версия на сервере")
        assert current()==latest
        assert writes[-1][1]["expected_revision"]==original["revision"]
        if screenshot:
            card.screenshot(path=screenshot)
        card.get_by_role("button",name="Оставить мой черновик",exact=True).click()
        expect(box).to_have_value("3")
        expect(save).to_be_enabled()
        assert current()==latest  # Explicit rebase isn't a write.
        save.click()
        expect(page.get_by_text("Настройки канала сохранены.",exact=True)).to_be_visible()
        actual=current()
        assert actual["collect_seconds"]==3 and actual["review_topics"] and not actual["guest_choices"]
        assert writes[-1][1]["expected_revision"]==latest["revision"]

        box.fill("2")
        latest=edit_config(collect_seconds=1)
        save.click()
        expect(card.get_by_role("alert")).to_be_visible()
        expect(box).to_have_value("2")
        card.get_by_role("button",name="Загрузить актуальное",exact=True).click()
        expect(box).to_have_value("1")
        assert current()==latest

        form=bot.get_by_role("form",name="Приветствие бота")
        draft=form.get_by_label("Текст приветствия")
        saveg=form.get_by_role("button",name="Сохранить приветствие",exact=True)
        expect(draft).to_be_visible()
        initial=page.request.get(greeting_url).json()
        mine="Синтетический черновик A"
        draft.fill(mine)
        latest=post(greeting_url,{"text":"Синтетический текст B","expected_revision":initial["revision"]})
        saveg.click()
        expect(form.get_by_role("alert")).to_contain_text("Черновик не потерян")
        expect(draft).to_have_value(mine)
        expect(form).to_contain_text(latest["text"])
        expect(saveg).to_be_disabled()
        assert page.request.get(greeting_url).json()==latest
        assert writes[-1][1]["expected_revision"]==initial["revision"]
        form.get_by_role("button",name="Оставить мой черновик",exact=True).click()
        expect(draft).to_have_value(mine)
        expect(saveg).to_be_enabled()
        assert page.request.get(greeting_url).json()==latest
        saveg.click()
        expect(page.get_by_text("Приветствие сохранено:",exact=False)).to_be_visible()
        assert page.request.get(greeting_url).json()["text"]==mine
        assert writes[-1][1]["expected_revision"]==latest["revision"]
        actual=page.request.get(greeting_url).json()
        draft.fill("Черновик C")
        latest=post(greeting_url,{"text":"Синтетический текст D","expected_revision":actual["revision"]})
        saveg.click()
        expect(form.get_by_role("alert")).to_be_visible()
        form.get_by_role("button",name="Загрузить актуальное",exact=True).click()
        expect(draft).to_have_value(latest["text"])
        expect(saveg).to_be_disabled()
        assert page.request.get(greeting_url).json()==latest
        assert not errors,errors
        browser.close()
    print("PASS browser: conflict on both editors preserves drafts and requires explicit keep/load then save")


if __name__=="__main__":
    from django.db import connections
    args=argparse.ArgumentParser()
    args.add_argument("build")
    args.add_argument("--screenshot")
    p=args.parse_args()
    build=Path(p.build).resolve()
    assert build!=stand.HERE/"dist" and (build/"index.html").is_file()
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        try:
            app=stand.initialize(owner,pin)
            from axon.channels import http
            import lab_urls
            lab_urls.DIST=build
            for pattern in lab_urls.urlpatterns:
                if pattern.pattern._route=="part1/assets/<str:path>":
                    pattern.default_args["document_root"]=build/"assets"
            with patch.object(http,"setting",return_value=""),stand.browser_server(app) as server:
                thread=Thread(target=server.serve_forever,daemon=True)
                thread.start()
                try:
                    run_ui(f"http://127.0.0.1:{server.server_port}/part1/",pin,p.screenshot)
                finally:
                    server.shutdown();thread.join()
        finally:
            connections.close_all()
