"""Browser acceptance for the Nomad Camp redesign. Disposable stand only; no live hotel or external model."""
import os
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from playwright.sync_api import expect

from verify_p2 import human_chat
from verify_p3 import overflow


def run_nomad(s):
    page, base = s.page, s.base
    out = Path(__file__).resolve().parent / "checks"
    out.mkdir(exist_ok=True)
    guest = page.context.browser.new_context(viewport={"width": 1392, "height": 900}, locale="ru-RU")
    web = guest.new_page()
    errors = []
    web.on("pageerror", lambda exc: errors.append(str(exc)))
    try:
        # A fresh visitor sees the guide, not a fabricated price, automatic request or sent message.
        posted = []
        web.on("request", lambda req: posted.append(req.url) if req.method == "POST" else None)
        web.goto(base + "/part1/chat.html?org=nomad-lab&profile=hotel")
        guide = web.locator("#wc-guide")
        expect(guide).to_be_visible()
        expect(web.get_by_text("Учебная демонстрация", exact=True)).to_be_visible()
        only_guide = os.getenv("LAB_NO_INTEGRATIONS") == "1"
        if only_guide:
            expect(web.get_by_text("Свободный диалог с моделью в этом режиме отключён.", exact=False)).to_be_visible()
            expect(web.get_by_label("Сообщение", exact=True)).to_have_count(0)
            search = web.get_by_role("searchbox", name="Что хотите узнать?")
            search.fill("трансфер")
            expect(web.get_by_text("Найдено тем:", exact=False)).to_be_visible()
            link = web.locator(".wc-guide-search a").first
            expect(link).to_be_visible()
            assert urlsplit(link.get_attribute("href")).netloc == "nomadcamp.kg"
            web.get_by_role("button", name="Очистить").click()
            assert not posted, "Using the offline guide must not open or modify a conversation"
        else:
            guide.locator("summary").first.click()
            link = guide.locator("details[open] a").first
            expect(link).to_be_visible()
            assert urlsplit(link.get_attribute("href")).netloc == "nomadcamp.kg"
            web.get_by_role("group", name="Подставить вопрос без отправки").get_by_role("button", name="Время заезда").click()
            expect(web.get_by_label("Сообщение", exact=True)).not_to_have_value("")
            assert not posted, "A quick prompt must only fill the draft"
            web.get_by_label("Сообщение", exact=True).fill("")
        variant = "guide" if only_guide else "guest"
        web.screenshot(path=out / f"nomad-{variant}-desktop.png", animations="disabled")
        for width in (320, 390, 768):
            web.set_viewport_size({"width": width, "height": 844})
            assert overflow(web) <= 1, ("guest", width, overflow(web))
        web.set_viewport_size({"width": 390, "height": 844})
        web.screenshot(path=out / f"nomad-{variant}-mobile.png", animations="disabled")
        for slug, code in (("steppe-hostel", "hotel"), ("nomad-lab", "sport")):
            endpoint = f"{base}/api/{slug}/part1/web-chat?profile={code}&include=property"
            answer = web.request.get(endpoint)
            assert answer.ok and answer.json()["property"] is None, (slug, code, answer.status)
            web.goto(f"{base}/part1/chat.html?org={slug}&profile={code}")
            expect(web.get_by_role("log", name="Переписка")).to_be_visible()
            expect(web.locator("#wc-guide")).to_have_count(0)
            assert "Nomad Camp" not in web.locator("body").inner_text()
    finally:
        guest.close()
    assert not errors, errors

    # Search sections and open the real, tenant-scoped queue. The preset changes the actual HTTP query.
    human_chat(s)
    page.get_by_role("button", name="Найти раздел").click()
    jump = page.get_by_role("dialog", name="Быстрый переход")
    jump.get_by_role("searchbox").fill("Заявки")
    jump.get_by_role("button").filter(has_text="Заявки").click()
    expect(page.get_by_role("heading", name="Заявки", exact=True)).to_be_visible()
    preset = page.get_by_role("button", name="В работе у команды", exact=True)
    with page.expect_response(lambda res: "/part1/queue?" in res.url and
                              parse_qs(urlsplit(res.url).query).get("mode") == ["human"] and res.status == 200):
        preset.click()
    expect(preset).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_role("region", name="Очередь").get_by_role("button", name="Открыть").first).to_be_visible()
    expect(page.locator("main fieldset.ax-body")).to_be_enabled()
    page.screenshot(path=out / "nomad-queue.png", animations="disabled")
    page.get_by_role("button", name="Сбросить все фильтры").click()
    expect(page.get_by_role("button", name="Все обращения", exact=True)).to_have_attribute("aria-pressed", "true")

    s.click("Диалоги")
    inbox = page.get_by_role("region", name="Список диалогов")
    inbox.get_by_role("searchbox").fill("неизвестное-слово-для-проверки")
    expect(inbox.get_by_role("status")).to_contain_text("Показано: 0")
    inbox.get_by_role("checkbox", name="Только непрочитанные").check()
    inbox.get_by_role("button", name="Сбросить фильтры").click()
    expect(inbox.get_by_role("searchbox")).to_have_value("")
    expect(inbox.get_by_role("checkbox", name="Только непрочитанные")).not_to_be_checked()
    for width in (390, 768, 1366):
        page.set_viewport_size({"width": width, "height": 900})
        assert overflow(page) <= 1, ("inbox", width, overflow(page))
    page.get_by_label("Организация").select_option("steppe-hostel")
    expect(page.locator("nav").get_by_role("button", name="Бизнес-процесс")).to_have_count(0)
    page.get_by_role("button", name="Найти раздел").click()
    expect(page.get_by_role("dialog").get_by_role("button").filter(has_text="Команда")).to_have_count(0)
    print("PASS: guide source and demo labels, prompt without transmission, separation from sport and "
          "Steppe Hostel, real queue preset, role-aware section search, inbox filters, 320–1392px.", flush=True)
