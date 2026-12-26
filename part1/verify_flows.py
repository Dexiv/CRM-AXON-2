"""Browser checks for C01 (schema v2), C02–C04 (takeover, confirmation, card, role visibility) and D06 (deliveries).

Called from verify.verify with its page and helpers, after the D05 block: the channel made there is reused.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from uuid import uuid4

from playwright.sync_api import expect

STOPPED = "Диалог передан сотруднику, автоматические действия остановлены"
SHOTS = Path(__file__).resolve().parent / "checks"
UNRESOLVED = "Результат отправки гостю не подтверждён. Сначала сверьте доставку."


@dataclass(frozen=True)
class Stand:
    page: object
    context: object
    url: str
    api_url: str
    base: str
    post: Callable
    click: Callable
    has: Callable
    login: Callable
    owner_sql: Callable
    channel_id: str


def guest_post(s, chat, body, token):
    csrf = next(c["value"] for c in s.page.context.cookies() if c["name"] == "axon_part1_csrf")
    return s.page.request.post(s.api_url + f"chats/{chat}", data={"event_id": str(uuid4()), **body},
                               headers={"X-CSRFToken": csrf, "X-Chat-Token": token})


def relogin(s, username):
    s.click("Выйти")
    s.login(username)
    expect(s.page.get_by_role("button", name="Выйти")).to_be_visible()


def created_chat(page):
    return page.expect_response(lambda r: r.url.endswith("/chats") and r.request.method == "POST")


def fill_v2(page, values):
    for label, value in values.items():
        field = page.get_by_role("form", name="Заявка гостя").get_by_label(label, exact=True)
        if field.evaluate("e => e.tagName") == "SELECT":
            field.select_option(value)
        else:
            field.fill(value)


def check_general(s):
    """C01, schema v2: update with the revision, missing fields, stale revision, submit without a price, handoff."""
    page, has, click = s.page, s.has, s.click
    general = next(p for p in page.request.get(s.api_url + "part1/me").json()["profiles"] if p["title"] == "Заявка на мероприятие")
    assert general["code"].startswith("flow_"), general
    builder_versions = s.owner_sql(f"SELECT number, published_by_id IS NOT NULL FROM axon_profileversion v JOIN axon_profile p "
                                   f"ON p.id = v.profile_id WHERE p.code = '{general['code']}'")
    assert builder_versions == [(1, True)], builder_versions
    page.get_by_label("Профиль").select_option(label=general["title"])
    click("Бизнес-процесс")
    has("универсальной схемы v2 создан и опубликован конструктором AXON")
    click("Путь гостя")
    has("Расчёта цены в этом профиле нет")
    with created_chat(page) as info:
        click("Начать обращение")
    chat = info.value.json()
    has("Не заполнено: Тема обращения, Формат, Число участников, Дата мероприятия, Перезвонить.")
    submit = page.get_by_role("button", name="Отправить заявку")
    expect(submit).to_be_disabled()
    fill_v2(page, {"Тема обращения": "Выездной семинар", "Формат": "Онлайн", "Число участников": "12",
                   "Дата мероприятия": "2027-02-01", "Перезвонить": "true"})
    click("Сохранить данные")
    has("Не заполнено: Телефон.")
    expect(submit).to_be_disabled()
    page.get_by_label("Телефон", exact=True).fill("+996 555 010 203")
    click("Сохранить данные")
    has("Все данные заполнены")
    state = page.request.get(s.api_url + f"chats/{chat['id']}", headers={"X-Chat-Token": chat["token"]}).json()
    assert state["allowed"] == ["update", "handoff", "submit"] and state["missing"] == [], state
    old = guest_post(s, chat["id"], {"action": "update", "fields": {"participants": 13}, "revision": state["revision"] - 1}, chat["token"])
    assert old.status == 409 and old.json()["error"] == "stale_revision", old.text()
    # Another tab of the guest changes a value: the page's revision is now stale and submit is refused, then re-read.
    other = guest_post(s, chat["id"], {"action": "update", "fields": {"participants": 15}, "revision": state["revision"]}, chat["token"])
    assert other.status == 200, other.text()
    click("Отправить заявку")
    has("Заявка уже изменилась")
    has("Форма обновлена с сервера")
    expect(page.get_by_label("Число участников", exact=True)).to_have_value("15")
    click("Отправить заявку")
    has("Заявка зарегистрирована")
    page.screenshot(path=SHOTS / "general.png", full_page=True)
    form_text = page.get_by_role("form", name="Заявка гостя").inner_text()
    assert "KGS" not in form_text and "Итого" not in form_text, form_text
    final = page.request.get(s.api_url + f"chats/{chat['id']}", headers={"X-Chat-Token": chat["token"]}).json()
    assert final["stage"] == "submitted" and final["submission"], final
    again = guest_post(s, chat["id"], {"action": "submit", "revision": final["revision"]}, chat["token"])
    assert again.status == 409 and again.json()["error"] == "already_submitted", again.text()
    click("Позвать сотрудника")
    has("Диалог передан и ждёт сотрудника")
    late = guest_post(s, chat["id"], {"action": "update", "fields": {"participants": 2}, "revision": final["revision"] + 1}, chat["token"])
    assert late.status == 409 and late.json()["error"] == "automation_stopped", late.text()
    return general, chat


def check_takeover(s):
    """C02: after a takeover the guest can no longer start quote or accept; the page shows the server's refusal.
    C03/C04 (e): the card shows collection, mode, deal, version, owner, confirmation, expiry, calculation and history apart."""
    page, has, click = s.page, s.has, s.click
    page.get_by_label("Профиль").select_option("hotel")
    click("Путь гостя")
    with created_chat(page) as info:
        click("Получить расчёт")
    chat = info.value.json()
    has("Предложение действует")
    click("Подтвердить заявку")
    click("Позвать сотрудника")
    has("Диалог передан")
    offer = page.request.get(s.api_url + f"chats/{chat['id']}?case_id={chat['case_id']}").json()["offer_history"][0]
    staff = s.context.new_page()
    staff.goto(s.url)
    staff.get_by_role("button", name="Заявки", exact=True).click()
    staff.locator(".line").filter(has_text=chat["case_id"][:8]).get_by_role("button", name="Открыть").click()
    staff.get_by_role("button", name="Взять диалог", exact=True).click()
    facts = staff.get_by_role("definition")
    expect(staff.get_by_label("Состояние заявки")).to_contain_text("Владелец диалога")
    for value in ("Заявка подана", "У сотрудника", "Вы", "Подача подтверждена"):
        expect(facts.filter(has_text=value).first).to_be_visible()
    staff.get_by_text("Расчёт AXON").click()
    expect(staff.get_by_text("Основание цены")).to_be_visible()
    calc = offer["evidence"]["calculation"]
    unit = {"night": "ночь", "package": "пакет", "participant": "участник"}[calc["unit"]]
    # The line repeats AXON's stored basis: a package of two nights is «пакет × 1», not two nightly prices.
    expect(staff.get_by_text(f"{unit} × {calc['quantity']} по {calc['amount']} {offer['currency']}")).to_be_visible()
    staff.get_by_text("История действий по заявке").click()
    expect(staff.get_by_text("Сотрудник принял диалог", exact=False).first).to_be_visible()
    staff.get_by_text("Служебные записи").click()
    notes = staff.locator("details").filter(has_text="Служебные записи")
    expect(notes.get_by_text("Сотрудник принял диалог.")).to_be_visible()
    assert "Подтверждаю" not in notes.inner_text()
    staff.screenshot(path=SHOTS / "card.png", full_page=True)
    staff.close()
    click("Проверить состояние диалога")
    has("Диалог ведёт сотрудник. Новый расчёт и подтверждение от гостя сервер не принимает.")
    click("Запросить новый расчёт")
    has(STOPPED)
    fields = {"category": "Twin", "adults": 2, "rooms": 1, "children_ages": "none"}
    quote = guest_post(s, chat["id"], {"action": "quote", "case_id": chat["case_id"], "fields": fields}, chat["token"])
    assert quote.status == 409 and quote.json()["error"] == "automation_stopped", quote.text()
    accept = guest_post(s, chat["id"], {"action": "accept", "case_id": chat["case_id"], "offer_id": offer["id"],
                                        "fields": {"contact": "guest@example.invalid"}}, chat["token"])
    assert accept.status == 409 and accept.json()["error"] == "automation_stopped", accept.text()


def check_unconfirmed(s):
    """C02 (b): a dialogue taken before any confirmation explains why and in which order the work may go on."""
    page, has, click = s.page, s.has, s.click
    chat = s.post("chats", {"profile": "hotel"}).json()
    assert guest_post(s, chat["id"], {"action": "handoff"}, chat["token"]).status == 200
    taken = s.post(f"chats/{chat['id']}", {"action": "take", "case_id": chat["case_id"], "event_id": str(uuid4())})
    assert taken.status == 200, taken.text()
    click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    page.locator(".line").filter(has_text=chat["case_id"][:8]).get_by_role("button", name="Открыть").click()
    reason = page.get_by_role("region", name="Почему нет подтверждения")
    expect(reason).to_contain_text("Гость не подтвердил заявку до передачи диалога")
    expect(reason).to_contain_text("Уточните данные у гостя ответом в переписке.")
    expect(reason).to_contain_text("Сейчас доступно:")
    expect(page.get_by_label("Состояние заявки")).to_contain_text("Нет подтверждения")
    expect(page.get_by_label("Состояние заявки")).to_contain_text("Предложения не было")


def check_employee_v2(s, general, chat):
    """C01 end and C03 (c): the employee takes the v2 case; before that the server gives nothing of it."""
    page, has, click = s.page, s.has, s.click
    relogin(s, "employee_b")
    expect(page.get_by_role("heading", name="Заявки", exact=True)).to_be_visible()
    case_url = s.api_url + f"chats/{chat['id']}?case_id={chat['case_id']}"
    form_url = s.api_url + f"part1/chats/{chat['id']}/form"
    assert page.request.get(case_url).status == 404 and page.request.get(form_url).status == 404
    rows = page.request.get(s.api_url + f"part1/queue?profile={general['code']}&closed=all").json()["cases"]
    row = next(r for r in rows if r["id"] == chat["case_id"])
    assert row["customer"] is None and row["deal_stage"] is None, row
    page.get_by_label("Профиль").select_option(label=general["title"])
    line = page.locator(".line").filter(has_text=chat["case_id"][:8])
    expect(line.get_by_text("Свободный диалог")).to_be_visible()
    line.get_by_role("button", name="Взять диалог").click()
    summary = page.get_by_label("Состояние заявки")
    for text in ("Заявка отправлена гостем", "Подача подтверждена", "Воронка в этой версии не настроена", "Вы", "v1"):
        expect(summary).to_contain_text(text)
    expect(page.get_by_role("region", name="Почему нет подтверждения")).to_have_count(0)
    page.get_by_text("Данные заявки").click()
    expect(page.locator(".line").filter(has_text="Тема обращения").get_by_text("Выездной семинар")).to_be_visible()
    expect(page.locator(".line").filter(has_text="Телефон · приватное поле")).to_contain_text("+996 555 010 203")
    mine = page.request.get(case_url).json()
    assert "owner_unavailable" not in mine and all("related_cases" not in c["payload"] for c in mine["changes"]), mine
    assert page.request.get(form_url).json()["private"] == ["phone"]
    return chat


def seed_delivery(s):
    """A hotel web conversation on the D05 channel with an assistant reply stuck in sending and a review input."""
    web = s.post("chats", {"profile": "hotel"}).json()
    s.owner_sql(
        "WITH t AS (INSERT INTO axon_channelthread (id, tenant_id, channel_id, sender, conversation_id) "
        f"SELECT gen_random_uuid(), tenant_id, id, 'guest-D', '{web['id']}' FROM axon_channel WHERE id = '{s.channel_id}' "
        "RETURNING id, tenant_id, channel_id), "
        "m AS (INSERT INTO axon_message (id, tenant_id, conversation_id, case_number, command_digest, seq, event_id, author, body, created_at) "
        f"SELECT gen_random_uuid(), tenant_id, '{web['id']}', 1, '', 1, 'seed-d06/assistant', 'assistant', 'Ответ ассистента гостю D', now() "
        "FROM t RETURNING id), "
        "d AS (INSERT INTO axon_channeldelivery (id, tenant_id, thread_id, conversation_id, message_id, selection, state, external_id, "
        f"created_at, updated_at) SELECT gen_random_uuid(), t.tenant_id, t.id, '{web['id']}', m.id, '{{}}'::jsonb, 'sending', '', "
        "now() - interval '5 minutes', now() - interval '5 minutes' FROM t, m RETURNING id) "
        "INSERT INTO axon_channelinput (id, tenant_id, channel_id, arrival, plain_text, review_followup, external_id, sender, "
        "body, kind, refs, public, state, thread_id, created_at, updated_at, occurred_at) "
        "SELECT gen_random_uuid(), tenant_id, channel_id, 0, true, false, 'mid-D', 'guest-D', 'Вход D', "
        "'message', '[]'::jsonb, false, 'review', id, now(), now(), now() FROM t")
    thread = s.owner_sql(f"SELECT id FROM axon_channelthread WHERE conversation_id = '{web['id']}'")[0][0]
    return web, str(thread)


def business_now(s, web):
    chat = s.page.request.get(s.api_url + f"chats/{web['id']}").json()
    deal = s.page.request.get(s.api_url + f"cases/{web['case_id']}/deal").json()
    return chat["stage"], chat["revision"], chat["mode"], deal["stage"], deal["revision"]


def open_new_case(s, review):
    review.locator(".line").filter(has_text="Вход D").get_by_role("button", name="Открыть новую заявку").click()
    s.page.get_by_label("Причина решения").fill("Отдельная поездка гостя D")
    s.click("Подтвердить решение")


def check_deliveries(s):
    """D06: an unconfirmed send blocks a new case; reconciliation is separate from the business result."""
    page, has, click = s.page, s.has, s.click
    web, thread = seed_delivery(s)
    click("Каналы")
    review = page.get_by_role("region", name="Очередь разбора")
    review.get_by_role("button", name="Обновить очередь").click()
    open_new_case(s, review)
    has(UNRESOLVED)
    direct = s.post(f"channels/{s.channel_id}/threads/{thread}/cases",
                    {"event_id": str(uuid4()), "expected_seq": 1, "expected_cases": 1, "reason": "Новая заявка"})
    assert direct.status == 409 and direct.json()["error"] == "delivery_unresolved", direct.text()
    panel = page.get_by_role("region", name="Доставка сообщений")
    panel.get_by_role("button", name="Обновить доставки").click()
    stuck = panel.locator(".line").filter(has_text="Отправляется")
    expect(stuck).to_have_count(1)
    stuck.get_by_role("button", name="Пометить: результат неизвестен").click()
    has("Отправка помечена")
    before = business_now(s, web)
    unknown = panel.locator(".line").filter(has_text="Результат неизвестен")
    unknown.get_by_role("button", name="Сверить доставку").click()
    has("Сверка это не изменит")
    expect(page.get_by_label("Не доставлено · основание: отказ провайдера")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.get_by_role("form", name="Сверка доставки")).to_have_count(0)
    unknown.get_by_role("button", name="Сверить доставку").click()
    page.get_by_label("Не доставлено · основание: отказ провайдера").check()
    click("Подтвердить сверку")
    has("Доставка сверена: не доставлено. Бизнес-результат не изменился")
    page.screenshot(path=SHOTS / "deliveries.png", full_page=True)
    assert business_now(s, web) == before, (before, business_now(s, web))
    states = s.owner_sql(f"SELECT state FROM axon_channeldelivery WHERE conversation_id = '{web['id']}'")
    assert states == [("failed",)], states
    decided = s.owner_sql("SELECT payload->>'basis' FROM axon_audit WHERE topic = 'channel.delivery_reconciled'")
    assert decided == [("provider_rejection",)], decided
    open_new_case(s, review)
    has("Открыта заявка № 2")
    assert len(page.request.get(s.api_url + f"chats/{web['id']}").json()["cases"]) == 2


def check_closed_to_others(s):
    """Deliveries and case forms stay closed to an employee and to the other organization."""
    page = s.page
    relogin(s, "employee_b")
    assert page.request.get(s.api_url + f"channels/{s.channel_id}/deliveries").status == 403
    relogin(s, "admin2")
    steppe = s.base + "/api/steppe-hostel/"
    assert page.request.get(s.api_url + f"channels/{s.channel_id}/deliveries").status == 403
    assert page.request.get(steppe + f"channels/{s.channel_id}/deliveries").status == 404


def run_all(s):
    relogin(s, "demo")
    general, chat = check_general(s)
    check_takeover(s)
    check_unconfirmed(s)
    check_deliveries(s)
    check_employee_v2(s, general, chat)
    steppe = s.base + "/api/steppe-hostel/"
    check_closed_to_others(s)
    assert s.page.request.get(steppe + f"part1/chats/{chat['id']}/form").status == 404
    print("PASS: C01 schema v2 profile built and published by the AXON builder, guest update/missing/stale revision/submit "
          "without price/handoff; C02 guest quote and accept refused after takeover (automation_stopped) and shown to the guest; "
          "missing confirmation explained with the allowed order; C03 card shows collection, mode, deal, version, owner, "
          "confirmation, offer expiry, AXON calculation, action history, correspondence apart from notes; private field marked; "
          "v2 case closed to the employee before take; D06 unconfirmed send blocks a new case (UI and direct), mark unknown, "
          "reconcile as not delivered with the case and deal unchanged, then the new case opens; deliveries closed to employee "
          "and other tenant", flush=True)
