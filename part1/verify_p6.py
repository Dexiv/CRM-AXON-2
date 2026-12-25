"""Checks of package C of the channels plan: the website visitor's web chat (part1/chat.html, src/chat/), its public
greeting (web_chat.py) and two leftovers (the v2 guest form's draft restore, the replacement in the aftercare panel).

No network: the model is the core's openai_provider._post replaced in-process by verify_p5's fake; the real
part1/.env.stand is never read. The visitor is a separate browser context without a staff session; staff work in
the stand's main page. Every staff action reaches the visitor only through the page's own polling.

Called from verify.verify after verify_p5.run_p5 (and alone with PART1_VERIFY_ONLY=p6).
"""
import os
import re
from datetime import date, timedelta
from uuid import uuid4

from playwright.sync_api import expect

from verify_flows import SHOTS, created_chat, fill_v2, relogin
from verify_p3 import overflow, tab_to
from verify_p2 import queue_rows
from verify_p4 import guest_requests, open_card_of, stored_opening, submitted_by_guest
from verify_p5 import fake_model, get, post

SLUG = "nomad-lab"
ACCOUNT = "7000000003"
WIDTHS = (320, 390, 768, 1440)
LIVE = 20000
SAVED = "Добрый день! Это ИИ-ассистент {организация} на сайте. Подскажу по номерам и ценам."
VISITOR = "Здравствуйте, хочу номер на двоих"
REPLY = "Здравствуйте! Это администратор, номер для вас найдём."
LATER = "Спасибо, жду звонка"
CONTACT = "visitor@example.invalid"


class ModelOnly:
    """The model of this check: settings for the tenant and the fake transport; restored afterwards."""

    def __init__(self, tenant_id):
        from axon.core import openai_provider
        self.provider, self.model = openai_provider, fake_model()
        self.env = {"AXON_OPENAI_API_KEY": "stub-only", "AXON_OPENAI_MODEL": "stub-model", "AXON_MODEL_ORGS": str(tenant_id)}
        self.saved, self.original = {k: os.environ.get(k) for k in self.env}, openai_provider._post

    def __enter__(self):
        os.environ.update(self.env)
        self.provider._post = self.model
        return self

    def __exit__(self, *exc):
        self.provider._post = self.original
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def chat_url(s, query="org=nomad-lab&profile=hotel"):
    return s.base + "/part1/chat.html?" + query


def log(page):
    return page.get_by_role("log", name="Переписка")


def check_greeting_endpoint(s, visitor, organization):
    """Public and read-only: the text only; the saved channel greeting of the profile wins; another organization gets
    its own default; unknown organization 404, wrong query 400, no POST."""
    created = post(s, "channels", {"provider": "telegram", "account": ACCOUNT, "profile": "hotel"})
    post(s, f"part1/channels/{created['id']}/greeting", {"text": SAVED})
    expected = SAVED.replace("{организация}", organization)
    request = visitor.request
    answer = request.get(s.api_url + "part1/web-chat?profile=hotel")
    assert answer.status == 200 and answer.json() == {"text": expected}, (answer.status, answer.text())
    sport = request.get(s.api_url + "part1/web-chat?profile=sport").json()
    assert set(sport) == {"text"} and "занятие" in sport["text"] and organization in sport["text"], sport
    other = request.get(s.base + "/api/steppe-hostel/part1/web-chat?profile=hotel").json()["text"]
    assert "Steppe Hostel" in other and organization not in other and "на сайте" not in other, other
    for query, status in (("profile=flow_x", 400), ("profile=hotel&profile=sport", 400), ("profile=hotel&org=x", 400), ("", 400)):
        assert request.get(s.api_url + "part1/web-chat?" + query).status == status, query
    assert request.get(s.base + "/api/no-such-org/part1/web-chat?profile=hotel").status == 404
    assert request.post(s.api_url + "part1/web-chat?profile=hotel", data={}).status in (403, 405)
    # The same text for a signed-in employee and with a guest token: nothing more is revealed to anyone.
    assert get(s, "part1/web-chat?profile=hotel") == {"text": expected}
    return expected


def check_bad_links(vpage, s):
    vpage.goto(chat_url(s, "org=../api&profile=hotel"))
    expect(vpage.get_by_role("alert")).to_contain_text("Неверная ссылка на чат")
    vpage.goto(chat_url(s, "org=nomad-lab&profile=flow_x"))
    expect(vpage.get_by_role("alert")).to_contain_text("Неверная ссылка на чат")
    vpage.goto(chat_url(s, "org=no-such-org&profile=hotel"))
    expect(vpage.get_by_role("alert")).to_contain_text("Чат недоступен", timeout=LIVE)


def check_first_message(vpage, s, env, greeting):
    """The greeting first, then the visitor's message, «Ассистент печатает…» while the fake model thinks, its reply."""
    vpage.goto(chat_url(s))
    expect(vpage.get_by_role("heading", name="Онлайн-чат гостиницы")).to_be_visible()
    expect(vpage.get_by_text("Вам отвечает ИИ-ассистент")).to_be_visible()
    first = log(vpage).locator(".wc-bubble").first
    expect(first).to_contain_text("ИИ-ассистент")
    expect(first).to_contain_text(greeting)
    box = vpage.get_by_label("Сообщение", exact=True)
    box.fill("   ")
    expect(vpage.get_by_role("button", name="Отправить сообщение")).to_be_disabled()
    env.model.delay = 3
    box.fill(VISITOR)
    with created_chat(vpage) as info:
        box.press("Enter")
    expect(vpage.locator(".wc-typing")).to_have_text("Ассистент печатает…")
    expect(log(vpage).locator(".wc-bubble.guest")).to_contain_text(VISITOR)
    chat = info.value.json()
    answer = log(vpage).locator(".wc-bubble.assistant")
    expect(answer).to_have_count(2, timeout=LIVE)
    env.model.delay = 0
    expect(vpage.locator(".wc-typing")).to_have_text("", timeout=LIVE)
    expect(box).to_have_value("")
    assert env.model.calls, "the visitor's message must reach the (fake) model"
    return chat


def check_closed_to_others(s, chat, visitor):
    """While the assistant leads: employee_b sees nothing, admin2 nothing; the visitor's token opens no staff route."""
    chat_id = chat["id"]
    for path in ("part1/inbox", f"part1/inbox/{chat_id}"):
        assert visitor.request.get(s.api_url + path, headers={"X-Chat-Token": chat["token"]}).status == 403, path
    relogin(s, "employee_b")
    assert all(c["chat_id"] != chat_id for c in get(s, "part1/inbox")["conversations"])
    get(s, f"part1/inbox/{chat_id}", 404)
    post(s, f"part1/inbox/{chat_id}/takeover", {"event_id": str(uuid4())}, 403)
    relogin(s, "admin2")
    get(s, f"part1/inbox/{chat_id}", 404, base=s.base + "/api/steppe-hostel/")
    assert get(s, f"chats/{chat_id}?case_id={chat['case_id']}", 404, base=s.base + "/api/steppe-hostel/")
    relogin(s, "demo")


def staff_row(s, chat_id):
    return s.page.locator(f'.conversations button[data-chat="{chat_id}"]')


def check_in_dialogues(s, chat_id):
    """The web chat in «Диалоги» as «Веб-чат», readable by the administrator; the link to the visitor's page."""
    page = s.page
    s.click("Диалоги")
    link = page.get_by_role("link", name="Открыть веб-чат сайта")
    expect(link).to_have_attribute("href", "/part1/chat.html?org=nomad-lab&profile=hotel")
    expect(link).to_have_attribute("target", "_blank")
    row = staff_row(s, chat_id)
    expect(row).to_contain_text("Веб-чат", timeout=LIVE)
    expect(row).to_contain_text("Веб-гость")
    row.click()
    expect(page.locator("ol.thread .bubble.guest").filter(has_text=VISITOR)).to_be_visible(timeout=LIVE)
    expect(page.locator("ol.thread .bubble.assistant")).to_have_count(1, timeout=LIVE)


def check_consent(vpage, s, chat, arrival):
    """The card checks the data, the core quotes, the visitor confirms with a contact: a submitted request in the sales queue."""
    vpage.get_by_role("button", name="Рассчитать стоимость и оформить заявку").click()
    card = vpage.get_by_role("form", name="Расчёт заявки")
    expect(card.get_by_label("Заезд")).to_be_focused()
    vpage.keyboard.press("Escape")
    expect(card).to_have_count(0)
    opener = vpage.get_by_role("button", name="Рассчитать стоимость и оформить заявку")
    expect(opener).to_be_focused()
    opener.click()
    card.get_by_label("Заезд").fill(arrival.isoformat())
    card.get_by_label("Выезд").fill(arrival.isoformat())
    card.get_by_role("button", name="Рассчитать").click()
    expect(card.get_by_role("alert")).to_have_text("Дата выезда должна быть позже даты заезда.")
    card.get_by_label("Выезд").fill((arrival + timedelta(days=2)).isoformat())
    card.get_by_label("Взрослых").fill("2")
    card.get_by_label("Категория").select_option("Twin")
    card.get_by_role("button", name="Рассчитать").click()
    confirm = vpage.get_by_role("form", name="Подтверждение заявки")
    expect(confirm).to_contain_text("Расчёт:", timeout=LIVE)
    expect(confirm).to_contain_text("Предложение действует до")
    confirm.get_by_role("button", name="Подтвердить заявку").click()
    expect(confirm.get_by_role("alert")).to_have_text("Укажите телефон или почту для связи.")
    confirm.get_by_label("Телефон или почта для связи").fill(CONTACT)
    confirm.get_by_role("button", name="Подтвердить заявку").click()
    expect(vpage.get_by_text("Заявка подана.")).to_be_visible(timeout=LIVE)
    row = next(r for r in queue_rows(s, profile="hotel") if r["id"] == chat["case_id"])
    assert row["sale"] is True and row["assignee"] is None, row
    state = get(s, f"chats/{chat['id']}?case_id={chat['case_id']}")
    assert state["stage"] == "requested" and state["mode"] == "auto", state


def check_takeover_reply(vpage, s, env, chat):
    """The administrator takes the web chat over and replies; the visitor sees it by polling, and their answer reaches
    the staff thread without a model call."""
    page = s.page
    staff_row(s, chat["id"]).click()
    page.get_by_role("button", name="Перехватить диалог").click()
    box = page.get_by_label(re.compile(r"Ответ гостю \(Веб-чат, до 8000 символов\)"))
    expect(box).to_be_visible(timeout=LIVE)
    box.fill(REPLY)
    box.press("Control+Enter")
    expect(page.locator("ol.thread .bubble.staff").filter(has_text=REPLY)).to_be_visible(timeout=LIVE)
    staff = log(vpage).locator(".wc-bubble.staff").filter(has_text=REPLY)
    expect(staff).to_be_visible(timeout=LIVE)
    expect(staff).to_contain_text("Сотрудник")
    expect(staff).not_to_contain_text("demo")
    expect(log(vpage).locator(".wc-bubble.system").filter(has_text="Сотрудник принял диалог.")).to_be_visible()
    expect(vpage.get_by_role("button", name="Позвать сотрудника")).to_have_count(0)
    calls = len(env.model.calls)
    vpage.get_by_label("Сообщение", exact=True).fill(LATER)
    vpage.get_by_role("button", name="Отправить сообщение").click()
    expect(log(vpage).locator(".wc-bubble.guest").filter(has_text=LATER)).to_be_visible(timeout=LIVE)
    expect(page.locator("ol.thread .bubble.guest").filter(has_text=LATER)).to_be_visible(timeout=LIVE)
    assert len(env.model.calls) == calls, "a message to staff must not call the model"


def check_restore_and_layout(vpage, s, chat):
    """A reload reopens the same chat with its history; keyboard path to the message box; no horizontal scroll."""
    with created_chat(vpage) as again:
        vpage.reload()
    reopened = again.value.json()
    assert reopened["id"] == chat["id"] and reopened.get("duplicate") is True, reopened
    expect(vpage.get_by_text("Переписка восстановлена.")).to_be_visible(timeout=LIVE)
    expect(log(vpage).locator(".wc-bubble.staff").filter(has_text=REPLY)).to_be_visible(timeout=LIVE)
    expect(vpage.get_by_text("Заявка подана.")).to_be_visible()
    vpage.locator("body").focus()
    tab_to(vpage, "el.id === 'wc-text'", limit=20)
    assert vpage.evaluate("getComputedStyle(document.activeElement).outlineStyle") not in ("none", "")
    try:
        for width in WIDTHS:
            vpage.set_viewport_size({"width": width, "height": 800})
            vpage.wait_for_timeout(150)
            assert overflow(vpage) <= 1, (width, "web chat", overflow(vpage))
            if width == 390:
                vpage.screenshot(path=SHOTS / "webchat.png", full_page=True)
    finally:
        vpage.set_viewport_size({"width": 1366, "height": 850})


def check_end(vpage, s, chat):
    """«Завершить чат»: Escape keeps it, the confirmation ends it; the old token is refused, the key forgotten."""
    opener = vpage.get_by_role("button", name="Завершить чат")
    opener.click()
    dialog = vpage.get_by_role("alertdialog", name="Завершить чат?")
    expect(dialog.get_by_role("button", name="Отмена")).to_be_focused()
    vpage.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(opener).to_be_focused()
    opener.click()
    dialog.get_by_role("button", name="Завершить чат").click()
    expect(vpage.get_by_text("Чат завершён.")).to_be_visible(timeout=LIVE)
    expect(log(vpage).locator(".wc-bubble")).to_have_count(1)
    old = vpage.request.get(s.api_url + f"chats/{chat['id']}?case_id={chat['case_id']}", headers={"X-Chat-Token": chat["token"]})
    assert old.status == 403, (old.status, old.text())
    assert stored_opening(vpage) == []


def check_v2_restore(s):
    """Leftover (a): the schema v2 guest form returns its draft after a reload and ends the session like the hotel page."""
    page = s.page
    general = next(p for p in get(s, "part1/me")["profiles"] if p["schema"] == 2)
    s.click("Заявки")
    page.get_by_label("Профиль").select_option(label=general["title"])
    s.click("Путь гостя")
    page.get_by_label("Запомнить черновик в этом браузере (до суток и до выхода из учётной записи)").check()
    with created_chat(page) as info:
        s.click("Начать обращение")
    chat = info.value.json()
    fill_v2(page, {"Тема обращения": "Семинар после перезагрузки"})
    s.click("Сохранить данные")
    s.has("Не заполнено: Формат")
    page.reload()
    expect(page.get_by_role("button", name="Выйти")).to_be_visible()
    page.get_by_label("Профиль").select_option(label=general["title"])
    with created_chat(page) as again:
        s.click("Путь гостя")
    assert again.value.json()["id"] == chat["id"] and again.value.json().get("duplicate") is True, again.value.json()
    s.has("Черновик восстановлен")
    expect(page.get_by_role("form", name="Заявка гостя").get_by_label("Тема обращения", exact=True)).to_have_value("Семинар после перезагрузки")
    s.click("Завершить и начать новый чат")
    s.has("Сессия завершена")
    expect(page.get_by_role("button", name="Начать обращение")).to_be_visible()
    old = page.request.get(s.api_url + f"chats/{chat['id']}", headers={"X-Chat-Token": chat["token"]})
    assert old.status == 403, (old.status, old.text())
    assert stored_opening(page) == []


def check_replacement_panel(s, arrival):
    """Leftover (b): the administrator's decision panel shows the replacement's dates and price before approving."""
    chat = submitted_by_guest(s)
    guest = guest_requests(s)
    for label in ("Новая дата заезда", "Новая дата выезда"):
        field = guest.get_by_label(label)
        field.fill((date.fromisoformat(field.input_value()) + timedelta(days=7)).isoformat())
    guest.get_by_role("button", name="Изменить заявку").click()
    expect(guest).to_contain_text("Изменённая заявка")
    guest.get_by_role("button", name="Подтвердить изменённую заявку").click()
    expect(guest).to_contain_text("ждёт решения администратора")
    open_card_of(s, chat["case_id"])
    panel = s.page.get_by_role("region", name="Запрос гостя после подачи")
    shown = panel.get_by_role("group", name="Изменённая заявка")
    start, end = arrival + timedelta(days=7), arrival + timedelta(days=9)
    expect(shown).to_contain_text("Замена №2", timeout=LIVE)
    expect(shown).to_contain_text(f"заезд {start:%d.%m.%Y}, выезд {end:%d.%m.%Y}")
    expect(shown).to_contain_text(re.compile(r"\d[\d ]* KGS"))
    expect(panel.get_by_role("button", name="Одобрить")).to_be_visible()


def run_p6(s):
    relogin(s, "demo")
    me = get(s, "part1/me")
    organization, arrival = me["organization"], date.fromisoformat(me["arrival"])
    tenant_id = s.owner_sql(f"SELECT id FROM axon_organization WHERE slug = '{SLUG}'")[0][0]
    visitor = s.context.browser.new_context(viewport={"width": 1366, "height": 850}, locale="ru-RU")
    errors = []
    try:
        vpage = visitor.new_page()
        vpage.set_default_timeout(4500)
        vpage.on("pageerror", lambda e: errors.append(str(e)))
        greeting = check_greeting_endpoint(s, visitor, organization)
        check_bad_links(vpage, s)
        with ModelOnly(tenant_id) as env:
            chat = check_first_message(vpage, s, env, greeting)
            check_closed_to_others(s, chat, visitor)
            check_in_dialogues(s, chat["id"])
            check_consent(vpage, s, chat, arrival)
            check_takeover_reply(vpage, s, env, chat)
            check_restore_and_layout(vpage, s, chat)
            check_end(vpage, s, chat)
        assert not errors, errors
    finally:
        visitor.close()
    check_v2_restore(s)
    check_replacement_panel(s, arrival)
    print("PASS p6: web chat page for an anonymous visitor: public greeting endpoint (text only, saved channel greeting "
          "of the profile, own default for another organization, 400/404/no POST), bad links refused, greeting bubble, "
          "AI disclosure, message with «Ассистент печатает…» and the fake model's reply, closed to employee_b, admin2 "
          "and the guest token, «Веб-чат» in «Диалоги» with the link, consent card (Escape, date check, quote, contact "
          "check, accept) makes a submitted request in the sales queue, takeover and reply seen by polling with the "
          "label «Сотрудник», the visitor's answer reaches staff without a model call, reload restores the chat, "
          "keyboard path, widths 320–1440, «Завершить чат» with Escape and confirmation refuses the old token and "
          "forgets the key; v2 guest form: draft restored after a reload, session ended; aftercare panel: replacement "
          "dates and price", flush=True)
