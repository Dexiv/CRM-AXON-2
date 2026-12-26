"""Browser acceptance on an isolated Vite build and disposable PostgreSQL only.

Pass a separately built part1 output directory; no replacement of tracked dist.
"""
import argparse
import secrets
from pathlib import Path
from threading import Thread

import stand
from tools import local


def run_ui(url,pin,screenshot=None):
    from playwright.sync_api import sync_playwright,expect
    with sync_playwright() as pw:
        chrome=next((str(p) for p in [Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")] if p.is_file()),None)
        browser=pw.chromium.launch(headless=True,**({"executable_path":chrome} if chrome else {}))
        ctx=browser.new_context(viewport={"width":1366,"height":900},locale="ru-RU")
        page=ctx.new_page()
        page.set_default_timeout(5500)
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(url)
        page.locator("input[name=username]").fill("demo")
        page.locator("input[name=password]").fill(pin)
        page.get_by_role("button",name="Войти",exact=True).click()
        expect(page.get_by_role("button",name="Прямой редактор",exact=True)).to_be_visible()
        page.get_by_role("button",name="Прямой редактор",exact=True).click()
        panel=page.locator('details[aria-label="Проверка одного перехода"]')
        panel.locator("summary").click()
        panel.get_by_label("Исходный этап",exact=True).select_option("work")
        panel.get_by_role("button",name="Проверить переходы",exact=True).click()
        completed=panel.locator("article.check").filter(has_text="В работе → Обработаны")
        expect(completed).to_contain_text("Нужно подтверждение гостя")
        expect(panel.locator("article.check").filter(has_text="В работе → Отказ")).to_contain_text("Доступен после указания причины")
        panel.get_by_label("Гость подтвердил заявку",exact=True).check()
        expect(panel.get_by_role("heading",name="Результат проверки")).to_have_count(0)
        panel.get_by_role("button",name="Проверить переходы",exact=True).click()
        expect(completed).to_contain_text("Переход доступен")
        panel.get_by_label("Исходный этап",exact=True).select_option("done")
        panel.get_by_role("button",name="Проверить переходы",exact=True).click()
        expect(panel.locator("article.check")).to_contain_text("Нет права на переход")
        panel.get_by_label("Роль сотрудника",exact=True).select_option("admin")
        panel.get_by_label("Причина уже указана (условно)",exact=True).check()
        panel.get_by_role("button",name="Проверить переходы",exact=True).click()
        expect(panel.locator("article.check")).to_contain_text("Переход доступен")
        if screenshot:
            panel.scroll_into_view_if_needed()
            panel.screenshot(path=screenshot)

        # Edit, save, check the current scenario set. Then another authorized
        # request changes scenario version while this page still shows old review.
        page.get_by_label("Название этапа 1",exact=True).fill("Новые заявки UI QA")
        page.get_by_role("button",name="Сохранить черновик",exact=True).click()
        expect(page.get_by_text("Черновик сохранён. Действующие правила остались прежними.",exact=False)).to_be_visible()
        confirm=page.get_by_role("button",name="Подтвердить набор",exact=True)
        if confirm.count():
            confirm.click()
        else:
            page.get_by_role("button",name="Проверить маршруты",exact=True).click()
        publish=page.get_by_role("button",name="Опубликовать",exact=True)
        expect(publish).to_be_enabled()
        address=url.split("/part1/")[0]+"/api/nomad-lab/part1/hotel/scenarios"
        state=page.request.get(address).json()
        csrf=next(c["value"] for c in ctx.cookies() if c["name"]=="axon_part1_csrf")
        response=page.request.post(address,data={"version":state["version"],"scenarios":state["scenarios"]},headers={"X-CSRFToken":csrf})
        assert response.ok,response.text()
        publish.click()
        expect(page.get_by_text("Набор сценариев изменился. Проверьте новый набор",exact=False)).to_be_visible()
        expect(publish).to_be_disabled()
        expect(page.get_by_label("Название этапа 1",exact=True)).to_have_value("Новые заявки UI QA")
        page.get_by_role("button",name="Загрузить актуальные сценарии и проверить",exact=True).click()
        expect(publish).to_be_enabled()
        publish.click()
        expect(page.get_by_text("Опубликована v",exact=False).first).to_be_visible()
        assert not errors,errors
        browser.close()
    print("PASS: actual editor browser rehearsal through server, explicit stale-review refresh before publication")


if __name__=="__main__":
    from django.db import connections
    args=argparse.ArgumentParser()
    args.add_argument("build")
    args.add_argument("--screenshot")
    options=args.parse_args()
    build=Path(options.build).resolve()
    assert build!=stand.HERE/"dist" and (build/"index.html").is_file()
    pin=secrets.token_hex(12)
    with local.cluster(local.WIN_BIN) as owner:
        try:
            app=stand.initialize(owner,pin)
            import lab_urls
            lab_urls.DIST=build
            # Static asset route captures the old root as kwargs; bind it here only.
            for pattern in lab_urls.urlpatterns:
                if pattern.pattern._route=="part1/assets/<str:path>":
                    pattern.default_args["document_root"]=build/"assets"
            with stand.browser_server(app) as server:
                thread=Thread(target=server.serve_forever,daemon=True)
                thread.start()
                try:
                    run_ui(f"http://127.0.0.1:{server.server_port}/part1/",pin,options.screenshot)
                finally:
                    server.shutdown();thread.join()
        finally:
            connections.close_all()

