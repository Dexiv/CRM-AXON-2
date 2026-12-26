"""Browser checks of package B of the channels plan: the staff UI «Диалоги» and the Telegram block of «Каналы».

Runs at the end of verify_p5.run_p5 inside its Environment: the same fake Telegram (getUpdates), fake transport
(sendMessage) and fake model; nothing leaves the process. Every update reaches the UI through the stand's own
webhook and the channel loop, and the UI sees it only by polling (no reload of the page).
"""
import re

from playwright.sync_api import expect

from verify_flows import SHOTS, relogin
from verify_p3 import WIDTHS, overflow, tab_to

GUEST_C, GUEST_D = 555000555666, 555000777888
UI_GREETING = "Здравствуйте! Это ИИ-ассистент {организация}. Расскажите, какие даты поездки вас интересуют."
OTHER_GREETING = UI_GREETING + " Ждём вас!"
GUEST_UI = "Нужен номер на троих"
LATER = "А завтрак включён?"
REPLY = "Завтрак включён, уточню остальное."
LIVE = 20000


def p5():
    import verify_p5
    return verify_p5


def row(page, digits):
    return page.get_by_role("region", name="Список диалогов").get_by_role("button", name=re.compile("…" + digits))


def thread_log(page):
    return page.locator("ol.thread")


def focused(page, script):
    return page.evaluate(f"(el => {script})(document.activeElement)")


def open_dialogues(s):
    s.click("Диалоги")
    expect(s.page.get_by_role("heading", name="Диалоги", exact=True)).to_be_visible()
    expect(s.page.get_by_text("Загружаем диалоги…")).to_have_count(0, timeout=LIVE)


def check_greeting_editor(s):
    """«Каналы»: runtime of the bot without secrets, the greeting saved, unchanged refused, a stale save refused."""
    page, v = s.page, p5()
    s.click("Каналы")
    bot = page.get_by_role("region", name="Telegram-бот " + v.BOT)
    status = bot.get_by_role("group", name="Состояние бота на стенде")
    expect(status).to_contain_text("@nomad_stub_bot")
    expect(status).to_contain_text("Модель включена в конфигурации; успешность запросов не подтверждена этим экраном.")
    expect(status).to_contain_text("stub-model")
    help_box=bot.locator("details").filter(has_text="Как подключить бота")
    help_box.locator("summary").click()
    expect(help_box).to_contain_text("Start.cmd --channels")
    help_box.locator("summary").click()
    assert "stub_token_never_sent" not in bot.inner_text()
    form = bot.get_by_role("form", name="Приветствие бота")
    box, save = form.get_by_label("Текст приветствия"), form.get_by_role("button", name="Сохранить приветствие")
    expect(box).to_have_value(v.NEW_GREETING)
    expect(save).to_be_disabled()
    box.fill(UI_GREETING)
    save.click()
    s.has("Приветствие сохранено")
    channel = next(c for c in v.get(s, "channels")["channels"] if c["account"] == v.BOT)["id"]
    v.post(s, f"part1/channels/{channel}/greeting", {"text": OTHER_GREETING})
    box.fill(UI_GREETING + " (вторая правка)")
    save.click()
    expect(form.get_by_role("alert")).to_contain_text("Черновик не потерян, сохранение не выполнено.")
    expect(box).to_have_value(UI_GREETING + " (вторая правка)")
    expect(save).to_be_disabled()
    expect(form).to_contain_text(OTHER_GREETING)
    form.get_by_role("button", name="Загрузить актуальное", exact=True).click()
    expect(box).to_have_value(OTHER_GREETING)
    box.fill(UI_GREETING)
    save.click()
    expect(page.locator("main > div[role=status]")).to_have_text(re.compile("Приветствие сохранено"), timeout=LIVE)
    expect(form.get_by_role("alert")).to_have_count(0)
    assert v.get(s, f"part1/channels/{channel}/greeting")["text"] == UI_GREETING


def check_live_thread(s, env, organization):
    """A /start and a guest message reach «Диалоги» by polling, with the channel, labels, delivery and «готовит ответ»."""
    page = s.page
    open_dialogues(s)
    env.telegram.push(GUEST_C, 1, "/start")
    item = row(page, "5666")
    expect(item).to_be_visible(timeout=LIVE)
    expect(item).to_contain_text("Telegram")
    expect(item).to_contain_text("Ведёт ассистент")
    expect(item.locator(".dot")).to_be_visible()
    item.click()
    log = thread_log(page)
    greeting = log.locator(".bubble.assistant.greeting")
    expect(greeting).to_contain_text("ИИ-ассистент · приветствие")
    expect(greeting).to_contain_text(UI_GREETING.replace("{организация}", organization))
    expect(greeting).to_contain_text("отправлено", timeout=LIVE)
    expect(log.locator(".bubble.guest").first).to_contain_text("/start")
    expect(item.locator(".dot")).to_have_count(0)
    env.model.delay = 7
    env.telegram.push(GUEST_C, 2, GUEST_UI)
    expect(page.locator(".typing")).to_have_text("Ассистент готовит ответ…", timeout=LIVE)
    expect(item).to_contain_text("готовит ответ…", timeout=LIVE)
    env.model.delay = 0
    expect(log.locator(".bubble.guest").filter(has_text=GUEST_UI)).to_be_visible(timeout=LIVE)
    answer = log.locator(".bubble.assistant:not(.greeting)")
    expect(answer).to_have_count(1, timeout=LIVE)
    expect(answer).to_contain_text("ИИ-ассистент")
    expect(answer).to_contain_text("отправлено", timeout=LIVE)
    expect(page.locator(".typing")).to_have_text("", timeout=LIVE)


def check_live_message(s, env):
    """A guest message to a dialogue led by staff appears in the open thread by polling and is announced politely."""
    page, log = s.page, thread_log(s.page)
    env.telegram.push(GUEST_C, 3, LATER)
    expect(log.locator(".bubble.guest").filter(has_text=LATER)).to_be_visible(timeout=LIVE)
    expect(page.locator("div.sr-only[aria-live=polite]")).to_contain_text(LATER)
    expect(page.locator(".typing")).to_have_text("")
    page.screenshot(path=SHOTS / "dialogues.png", full_page=True)


def check_takeover_reply(s, env):
    """The administrator takes over, the reply is checked against the channel limit, delivered and shown as sent."""
    page, log = s.page, thread_log(s.page)
    expect(page.get_by_role("button", name="Взять диалог")).to_have_count(0)
    page.get_by_role("button", name="Перехватить диалог").click()
    box = page.get_by_label(re.compile(r"Ответ гостю \(Telegram, до 4096 символов\)"))
    expect(box).to_be_visible(timeout=LIVE)
    expect(log.locator(".bubble.system").first).to_be_visible(timeout=LIVE)
    expect(row(page, "5666")).to_contain_text("Ведёте вы", timeout=LIVE)
    box.fill("я" * 4097)
    expect(page.get_by_text("4097 / 4096")).to_be_visible()
    page.get_by_role("button", name="Отправить").click()
    expect(page.get_by_role("form", name="Ответ гостю").get_by_role("alert")).to_contain_text("Не длиннее 4096 символов")
    box.fill(REPLY)
    box.press("Control+Enter")
    staff = log.locator(".bubble.staff").filter(has_text=REPLY)
    expect(staff).to_contain_text("demo", timeout=LIVE)
    expect(staff).to_contain_text("отправлено", timeout=LIVE)
    expect(box).to_have_value("")
    last = env.send.calls[-1]
    assert last["text"] == REPLY and last["recipient"] == str(GUEST_C), last


def check_request_and_card(s):
    """«Оформить заявку из диалога»: Escape returns focus, validation, the request and its system event, the card."""
    page, v = s.page, p5()
    chat = v.conversation_of(s, "5666")
    case_id = v.history(s, chat["chat_id"])["cases"][0]["id"]
    fields = v.get(s, f"part1/intake/{case_id}/dialogue")["fields"]
    panel = page.get_by_role("complementary", name="Гость и заявки")
    expect(panel).to_contain_text("Telegram")
    opener = panel.get_by_role("button", name="Оформить заявку из диалога")
    opener.click()
    form = panel.get_by_role("form", name="Оформление заявки №1")
    expect(form.locator("input, select, textarea").first).to_be_focused()
    page.keyboard.press("Escape")
    expect(form).to_have_count(0)
    expect(opener).to_be_focused()
    page.keyboard.press("Enter")
    expect(form).to_be_visible()
    adults = next((f for f in fields if f["id"] == "adults"), None)
    if adults and adults.get("min") is not None:
        form.get_by_label(adults["title"], exact=True).fill(str(adults["min"] - 1))
        form.get_by_role("button", name="Оформить заявку №1").click()
        expect(form.get_by_role("alert")).to_contain_text(adults["title"])
    if adults:
        form.get_by_label(adults["title"], exact=True).fill("2")
    form.get_by_label("Комментарий сотрудника").fill("Из диалога в Telegram (интерфейс)")
    form.get_by_role("button", name="Оформить заявку №1").click()
    expect(panel.get_by_text("Заявка №1 оформлена.")).to_be_visible(timeout=LIVE)
    expect(panel).to_contain_text("Оформлена: demo")
    expect(thread_log(page).locator(".bubble.system").filter(has_text="Создана заявка №1")).to_be_visible(timeout=LIVE)
    assert v.get(s, f"part1/intake/{case_id}")["staff"] is True
    panel.get_by_role("button", name="Открыть карточку заявки №1").click()
    card = page.get_by_role("article", name="Карточка заявки")
    expect(card).to_be_visible(timeout=LIVE)
    expect(page.locator("nav").get_by_role("button", name="Заявки")).to_have_attribute("aria-pressed", "true")
    expect(card.get_by_role("region", name="Создано сотрудником")).to_be_visible()
    expect(card).to_be_focused()


def check_keyboard_and_widths(s):
    """List → thread → composer by Tab with a visible focus; Escape closes the confirmation; no horizontal scroll."""
    page = s.page
    open_dialogues(s)
    page.locator("body").focus()
    tab_to(page, "!!el.dataset.chat && el.textContent.includes('5666')")
    assert page.evaluate("getComputedStyle(document.activeElement).outlineStyle") not in ("none", "")
    page.keyboard.press("Enter")
    expect(thread_log(page)).to_be_visible(timeout=LIVE)
    expect(page.locator("#thread-title")).to_be_focused()
    tab_to(page, "el.classList.contains('thread')", limit=10)
    tab_to(page, "el.tagName === 'TEXTAREA'", limit=20)
    tab_to(page, "el.textContent === 'Закрыть разговор'", limit=20)
    page.keyboard.press("Enter")
    dialog = page.get_by_role("alertdialog", name="Закрыть разговор?")
    expect(dialog.get_by_role("button", name="Отмена")).to_be_focused()
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(page.get_by_role("button", name="Закрыть разговор", exact=True)).to_be_focused()
    try:
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 900})
            expect(thread_log(page)).to_be_visible()
            page.wait_for_timeout(200)
            assert overflow(page) <= 1, (width, "dialogues", overflow(page))
            s.click("Каналы")
            page.wait_for_load_state("networkidle")
            assert overflow(page) <= 1, (width, "channels", overflow(page))
            open_dialogues(s)
            row(page, "5666").click()
    finally:
        page.set_viewport_size({"width": 1366, "height": 850})


def check_close(s):
    """«Закрыть разговор» with confirmation: the core closes the thread and the composer locks."""
    page = s.page
    page.get_by_role("button", name="Закрыть разговор").click()
    page.get_by_role("alertdialog", name="Закрыть разговор?").get_by_role("button", name="Закрыть разговор").click()
    expect(page.get_by_text("Разговор закрыт: отвечать в нём нельзя.")).to_be_visible(timeout=LIVE)
    expect(row(page, "5666")).to_contain_text("Закрыт", timeout=LIVE)
    expect(page.get_by_label(re.compile("Ответ гостю \\("))).to_have_count(0)


def check_others(s, env):
    """employee_b: no assistant tab, no assistant-led dialogue, no takeover; a waiting dialogue is hidden until taken.
    admin2: nothing of Nomad Lab."""
    page, v = s.page, p5()
    env.telegram.push(GUEST_D, 1, "/start")
    env.telegram.push(GUEST_D, 2, GUEST_UI)
    env.telegram.push(GUEST_D, 3, LATER)
    # The core hands the dialogue to staff after the stub model's repeated clarifications.
    chat = v.wait_for(lambda: (lambda c: c if c and c["mode"] == "waiting" else None)(v.conversation_of(s, "7888")),
                      "the fourth guest's dialogue waiting for staff", seconds=60)
    relogin(s, "employee_b")
    listed = v.get(s, "part1/inbox?filter=waiting")["conversations"]
    mine = next(c for c in listed if c["chat_id"] == chat["chat_id"])
    assert not mine["openable"] and mine["preview"] is None and mine["display_name"] == "Гость Telegram", mine
    open_dialogues(s)
    tabs = page.get_by_role("group", name="Какие диалоги показать")
    expect(tabs.get_by_role("button", name="Ведёт ассистент")).to_have_count(0)
    for digits in ("5666", "1222"):
        expect(row(page, digits)).to_have_count(0)
    expect(page.get_by_role("button", name="Перехватить диалог")).to_have_count(0)
    tabs.get_by_role("button", name="Ждут сотрудника").click()
    target = page.locator(f'.conversations button[data-chat="{chat["chat_id"]}"]')
    expect(target).to_contain_text("Содержимое скрыто", timeout=LIVE)
    target.click()
    expect(page.get_by_text("Возьмите его, чтобы читать переписку")).to_be_visible()
    page.get_by_role("button", name="Взять диалог").click()
    expect(thread_log(page).locator(".bubble.guest").filter(has_text=GUEST_UI)).to_be_visible(timeout=LIVE)
    expect(page.get_by_label(re.compile(r"Ответ гостю \(Telegram"))).to_be_visible(timeout=LIVE)
    expect(page.get_by_role("button", name="Закрыть разговор")).to_be_visible()
    relogin(s, "admin2")
    open_dialogues(s)
    for digits in ("7888", "5666", "1222", "3444"):
        expect(row(page, digits)).to_have_count(0)
    relogin(s, "demo")


def run_ui(s, env, organization):
    check_greeting_editor(s)
    check_live_thread(s, env, organization)
    check_takeover_reply(s, env)
    check_live_message(s, env)
    check_request_and_card(s)
    check_keyboard_and_widths(s)
    check_close(s)
    check_others(s, env)
    print("PASS p5 UI: «Каналы» bot status and greeting (saved, unchanged, stale), «Диалоги» by polling: /start greeting "
          "and assistant reply with labels, channel and delivery, «готовит ответ», takeover, reply limit and delivery, "
          "request from the dialogue with «Создана заявка №1», «Открыть карточку», keyboard path, Escape, widths "
          "390–1440, close; employee_b: no assistant dialogues, a waiting one hidden until taken, then readable, "
          "admin2 sees nothing of Nomad Lab", flush=True)
