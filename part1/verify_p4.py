"""Browser checks for the part 1 work on top of AXON 0.77: the core's new CRM endpoints reachable through the
part 1 routes and closed by role (package 2 of the 0.77 plan). Later packages add their checks here.

Called from verify.verify after verify_p3.run_p3 with the same page and helpers (and alone with
PART1_VERIFY_ONLY=p4 while debugging).
"""
from datetime import datetime, timedelta
from uuid import uuid4

from playwright.sync_api import expect

from verify_flows import relogin
from verify_p2 import get, membership, queue_rows

ADMIN_ONLY = ("confirmations", "aftercare")


def status(s, path, **headers):
    return s.page.request.get(s.api_url + path, headers=headers).status


def a_case(s):
    """A fresh web guest case: works in the full run and alone on an empty stand."""
    return s.post("chats", {"profile": "hotel"}).json()["case_id"]


def check_core_routes(s):
    """The administrator reaches the new queues and the per-case views of AXON 0.77 through part 1."""
    case = a_case(s)
    for path in (*ADMIN_ONLY, f"cases/{case}/confirmation", f"cases/{case}/aftercare"):
        assert status(s, path) == 200, (path, status(s, path))
    return case


def check_core_routes_closed(s, case):
    guest = s.post("chats", {"profile": "hotel"}).json()
    for path in (*ADMIN_ONLY, f"cases/{case}/confirmation", f"cases/{case}/aftercare"):
        assert status(s, path, **{"X-Chat-Token": guest["token"]}) == 403, ("guest", path)
    relogin(s, "employee_b")
    for path in (*ADMIN_ONLY, f"cases/{case}/confirmation", f"cases/{case}/aftercare"):
        assert status(s, path) == 403, ("employee_b", path, status(s, path))
    relogin(s, "admin2")
    for path in (*ADMIN_ONLY, f"cases/{case}/confirmation"):
        assert status(s, path) == 403, ("admin2", path, status(s, path))
    relogin(s, "demo")


def check_session_route(s):
    """The guest's session end of 0.77 is routed: the old token is refused afterwards."""
    key = uuid4().hex * 2
    chat = s.post("chats", {"profile": "hotel", "opening_key": key}).json()
    csrf = next(c["value"] for c in s.page.context.cookies() if c["name"] == "axon_part1_csrf")
    end = s.page.request.post(s.api_url + f"chats/{chat['id']}/draft-access", data={"action": "end_session", "opening_key": key},
                              headers={"X-CSRFToken": csrf, "X-Chat-Token": chat["token"]})
    assert end.status == 200 and end.json().get("new_chat_required") is True, (end.status, end.text())
    assert status(s, f"chats/{chat['id']}?case_id={chat['case_id']}", **{"X-Chat-Token": chat["token"]}) == 403


def submitted_by_guest(s):
    """The guest path in the browser up to «Подтвердить заявку», without calling a person: the chat stays automatic."""
    page = s.page
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    s.click("Путь гостя")
    with page.expect_response(lambda r: r.url.endswith("/chats") and r.request.method == "POST") as info:
        s.click("Получить расчёт")
    chat = info.value.json()
    s.has("Предложение действует")
    with page.expect_response(lambda r: f"chats/{chat['id']}" in r.url and r.request.method == "POST") as accepted:
        s.click("Подтвердить заявку")
    assert accepted.value.status == 200, accepted.value.text()
    return chat


def check_sales_queue(s):
    """Package 3: an employee sees a submitted request without an owner, depersonalized, and takes it."""
    page = s.page
    chat = submitted_by_guest(s)
    case = chat["case_id"]
    relogin(s, "employee_b")
    rows = queue_rows(s, profile="hotel")
    row = next((r for r in rows if r["id"] == case), None)
    assert row and row["next"] == "Взять заявку" and row["customer"] is None and row["deal_stage"] is None, row
    assert get(s, "part1/summary?profile=hotel")["total"] == len(rows)
    # Before taking: listed only. The card, the deal, notes, the staff record and transfer stay closed (404 / empty).
    for path in (f"chats/{chat['id']}?case_id={case}", f"cases/{case}/deal", f"part1/cases/{case}/service",
                 f"part1/intake/{case}"):
        assert status(s, path) == 404, ("before taking", path, status(s, path))
    assert get(s, f"part1/transfers?chat={chat['id']}")["conversations"] == []
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    line = page.get_by_role("region", name="Очередь").locator(".line").filter(has_text=case[:8])
    line.get_by_role("button", name="Взять заявку").click()
    s.has("Заявка закреплена за вами")
    detail = get(s, f"chats/{chat['id']}?case_id={case}")
    assert detail["mode"] == "human" and detail["owner"] == membership(s, "employee_b", "nomad-lab"), detail
    mine = next(r for r in queue_rows(s, profile="hotel") if r["id"] == case)
    assert mine["next"] == "Ответить гостю и перевести этап", mine
    relogin(s, "demo")
    other = next(r for r in queue_rows(s, profile="hotel") if r["id"] == case)
    assert other["next"] == "У другого сотрудника", other
    check_admin_opens_sale(s)
    relogin(s, "admin2")
    assert status(s, "part1/queue?profile=hotel") == 403
    relogin(s, "demo")


def check_admin_opens_sale(s):
    """The administrator keeps «Открыть» on a request waiting for sales: looking must not take it."""
    page = s.page
    chat = submitted_by_guest(s)
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    line = page.get_by_role("region", name="Очередь").locator(".line").filter(has_text=chat["case_id"][:8])
    expect(line).to_contain_text("Заявка ждёт сотрудника")
    expect(line.get_by_role("button", name="Взять заявку")).to_have_count(0)
    line.get_by_role("button", name="Открыть").click()
    s.has("Состояние сбора")
    assert get(s, f"chats/{chat['id']}?case_id={chat['case_id']}")["mode"] == "auto"


def open_card_of(s, case):
    page = s.page
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    page.get_by_role("region", name="Очередь").locator(".line").filter(has_text=case[:8]).get_by_role("button", name="Открыть").click()
    return page.get_by_role("region", name="Бронь")


def check_booking_confirmed(s):
    """Package 4: the administrator confirms the booking of a submitted request under an external number."""
    chat = submitted_by_guest(s)
    case = chat["case_id"]
    panel = open_card_of(s, case)
    expect(panel).to_contain_text("Бронь не подтверждена")
    panel.get_by_label("Внешний номер брони").fill("EX-P4-1")
    panel.get_by_label("Основание подтверждения").fill("Подтверждено в Exely по телефону")
    panel.get_by_role("button", name="Подтвердить бронь").click()
    expect(panel).to_contain_text("Подтверждена сотрудником · № EX-P4-1 · demo")
    booking = get(s, f"part1/cases/{case}/booking")
    assert booking["status"] == "confirmed" and booking["reason"] == "Подтверждено в Exely по телефону", booking
    info = get(s, f"cases/{case}/confirmation")
    again = s.post(f"cases/{case}/confirmation", {"event_id": str(uuid4()), "action": "confirm", "offer_id": info["offer_id"],
                                                   "expected_case_revision": info["case_revision"],
                                                   "expected_deal_revision": info["deal_revision"],
                                                   "reason": "второй раз", "reference": "EX-P4-2"})
    assert again.status == 409 and again.json()["error"] == "operation_exists", again.text()
    assert get(s, "part1/summary?profile=hotel")["money"]["booked"]["count"] >= 1
    relogin(s, "employee_b")
    assert status(s, f"part1/cases/{case}/booking") == 404
    relogin(s, "admin2")
    assert status(s, f"part1/cases/{case}/booking") == 403
    relogin(s, "demo")


def check_booking_unresolved(s):
    """A supplier reserve without a result (seeded: no Exely on the stand) is reviewed: marked unknown, then reconciled."""
    chat = submitted_by_guest(s)
    case = chat["case_id"]
    offer = get(s, f"cases/{case}/confirmation")["offer_id"]
    s.owner_sql("INSERT INTO axon_operation (id, tenant_id, case_id, offer_id, action_key, kind, state, receipt, created_at) "
                f"SELECT gen_random_uuid(), tenant_id, id, '{offer}', 'p4-reserve-{case}', 'reserve', 'pending', '', "
                f"now() - interval '20 minutes' FROM axon_case WHERE id = '{case}'")
    queued = get(s, "confirmations")["operations"]
    assert any(o["case_id"] == case and o["review_required"] for o in queued), queued
    panel = open_card_of(s, case)
    expect(panel).to_contain_text("Резерв у поставщика без результата")
    panel.get_by_label("Основание решения").fill("Поставщик не ответил")
    panel.get_by_role("button", name="Отметить исход неизвестным").click()
    expect(panel.get_by_role("button", name="Сверено: бронь есть")).to_be_visible()
    panel.get_by_label("Номер у поставщика").fill("R-P4-9")
    panel.get_by_label("Основание решения").fill("Сверено в кабинете поставщика")
    panel.get_by_role("button", name="Сверено: бронь есть").click()
    expect(panel).to_contain_text("Подтверждена у поставщика · № R-P4-9")


def guest_requests(s):
    """The guest's «Изменение заявки» block right after submitting (the page is still on «Путь гостя»)."""
    return s.page.get_by_role("region", name="Изменение заявки гостем")


def row_of(s, case):
    return next(r for r in queue_rows(s, profile="hotel", closed="all") if r["id"] == case)


def decide(s, case, button, reason):
    panel = open_card_of(s, case).page.get_by_role("region", name="Запрос гостя после подачи")
    panel.get_by_label("Основание решения по запросу").fill(reason)
    panel.get_by_role("button", name=button).click()
    return panel


def check_cancel_approved(s):
    """Package 5: the guest asks to cancel, the administrator approves; the card offers «Отказ» with a reason."""
    page = s.page
    chat = submitted_by_guest(s)
    case = chat["case_id"]
    guest = guest_requests(s)
    guest.get_by_role("button", name="Отменить заявку").click()
    expect(guest).to_contain_text("Запрос на отмену отправлен")
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    expect(page.get_by_role("region", name="Запросы гостей после подачи")).to_contain_text(case[:8])
    assert row_of(s, case)["next"] == "Решить запрос гостя: отмена"
    panel = decide(s, case, "Одобрить", "Гость позвонил и подтвердил отмену")
    expect(panel).to_contain_text("Отмена одобрена")
    panel.get_by_role("button", name="Перевести в «Отказ»").click()
    confirm = page.get_by_role("form", name="Подтверждение перехода")
    expect(confirm.get_by_label("Причина")).to_have_value("Гость отменил заявку после подачи (отмена одобрена)")
    confirm.get_by_role("button", name="Подтвердить переход").click()
    s.has("Этап изменён")
    row = row_of(s, case)
    assert row["lifecycle"] == "cancelled" and row["next"] == "Отказ", row


def check_change_approved(s):
    """The guest changes the dates: a replacement is quoted and confirmed by the guest; the administrator approves it."""
    page = s.page
    chat = submitted_by_guest(s)
    case = chat["case_id"]
    guest = guest_requests(s)
    # A week later keeps the length of stay and leaves the stand's package dates (they refuse an extension).
    for label in ("Новая дата заезда", "Новая дата выезда"):
        field = guest.get_by_label(label)
        field.fill((datetime.fromisoformat(field.input_value()) + timedelta(days=7)).date().isoformat())
    guest.get_by_role("button", name="Изменить заявку").click()
    expect(guest).to_contain_text("Изменённая заявка")
    guest.get_by_role("button", name="Подтвердить изменённую заявку").click()
    expect(guest).to_contain_text("ждёт решения администратора")
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    assert row_of(s, case)["next"] == "Решить запрос гостя: изменение"
    panel = decide(s, case, "Одобрить", "Даты подтверждены")
    expect(panel).to_contain_text("Заменена заявкой №2")
    original, replacement = row_of(s, case), next(r for r in queue_rows(s, profile="hotel", closed="all")
                                                 if r["chat_id"] == chat["id"] and r["case_number"] == 2)
    assert original["lifecycle"] == "replaced" and original["replaced_by"] == 2, original
    assert replacement["replaces"] == 1, replacement


def check_reject_and_withdraw(s):
    """A rejected cancellation leaves the request current; a request withdrawn by the guest leaves the queue."""
    page = s.page
    chat = submitted_by_guest(s)
    guest_requests(s).get_by_role("button", name="Отменить заявку").click()
    expect(guest_requests(s)).to_contain_text("Запрос на отмену отправлен")
    panel = decide(s, chat["case_id"], "Отклонить", "Бронь уже оплачена, отмена по правилам невозможна")
    expect(panel).to_contain_text("Запрос гостя отклонён")
    assert row_of(s, chat["case_id"])["lifecycle"] == "current"
    other = submitted_by_guest(s)
    guest = guest_requests(s)
    guest.get_by_role("button", name="Отменить заявку").click()
    expect(guest).to_contain_text("Запрос на отмену отправлен")
    guest.get_by_role("button", name="Отозвать запрос").click()
    expect(guest).to_contain_text("Запрос отозван")
    assert all(r["case_id"] != other["case_id"] for r in get(s, "aftercare")["requests"])
    assert row_of(s, other["case_id"])["lifecycle"] == "current"


def check_guest_sees_decision(s):
    """The guest reads the decision again: a rejection taken meanwhile brings back «Отменить заявку». Enter in a date
    field does not call a person (the change block is outside the guest form)."""
    chat = submitted_by_guest(s)
    guest = guest_requests(s)
    guest.get_by_label("Новая дата выезда").press("Enter")
    assert get(s, f"chats/{chat['id']}?case_id={chat['case_id']}")["mode"] == "auto"
    guest.get_by_role("button", name="Отменить заявку").click()
    expect(guest).to_contain_text("Запрос на отмену отправлен")
    snap = get(s, f"cases/{chat['case_id']}/aftercare")["aftercare"]
    rejected = s.post(f"cases/{chat['case_id']}/aftercare", {"event_id": str(uuid4()), "action": "reject", "offer_id": snap["offer_id"],
                                                             "expected_revision": snap["revision"], "reason": "Отмена невозможна"})
    assert rejected.status == 200, rejected.text()
    guest.get_by_role("button", name="Проверить решение").click()
    expect(guest).to_contain_text("Администратор отклонил запрос")
    expect(guest.get_by_role("button", name="Отменить заявку")).to_be_visible()


def stored_opening(page):
    return page.evaluate("Object.entries({...localStorage, ...sessionStorage}).filter(([k]) => k.startsWith('axon.opening:'))"
                         ".map(([, v]) => v)")


def check_guest_session(s):
    """Package 6: a remembered draft comes back after a reload; another browser cannot use its key; ending the session
    closes the old token and forgets the key."""
    page = s.page
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    s.click("Путь гостя")
    page.get_by_label("Запомнить черновик в этом браузере (до суток и до выхода из учётной записи)").check()
    # Non-default dates (a week later, outside the stand's package dates): the restored form must show them.
    stay = {}
    for label in ("Заезд", "Выезд"):
        field = page.get_by_label(label, exact=True)
        stay[label] = (datetime.fromisoformat(field.input_value()) + timedelta(days=7)).date().isoformat()
        field.fill(stay[label])
    with page.expect_response(lambda r: r.url.endswith("/chats") and r.request.method == "POST") as info:
        s.click("Получить расчёт")
    chat = info.value.json()
    s.has("Предложение действует")
    page.reload()
    expect(page.get_by_role("button", name="Выйти")).to_be_visible()
    page.get_by_label("Профиль").select_option("hotel")
    with page.expect_response(lambda r: r.url.endswith("/chats") and r.request.method == "POST") as again:
        s.click("Путь гостя")
    assert again.value.json()["id"] == chat["id"] and again.value.json().get("duplicate") is True, again.value.json()
    s.has("Черновик восстановлен")
    s.has("Предложение действует")
    s.click("Пересчитать")
    for label, value in stay.items():
        expect(page.get_by_label(label, exact=True)).to_have_value(value)
    [key] = stored_opening(page)
    other = s.context.browser.new_context()
    try:
        visitor = other.new_page()
        visitor.request.get(s.base + "/api/csrf")
        csrf = next(c["value"] for c in other.cookies() if c["name"] == "axon_part1_csrf")
        stolen = visitor.request.post(s.api_url + "chats", data={"profile": "hotel", "opening_key": key},
                                      headers={"X-CSRFToken": csrf})
        assert stolen.status == 403, (stolen.status, stolen.text())
    finally:
        other.close()
    s.click("Завершить и начать новый чат")
    s.has("Сессия завершена")
    assert status(s, f"chats/{chat['id']}?case_id={chat['case_id']}", **{"X-Chat-Token": chat["token"]}) == 403
    assert stored_opening(page) == []
    expect(page.get_by_role("button", name="Получить расчёт")).to_be_visible()


def run_p4(s):
    relogin(s, "demo")
    case = check_core_routes(s)
    check_core_routes_closed(s, case)
    check_session_route(s)
    check_sales_queue(s)
    check_booking_confirmed(s)
    check_booking_unresolved(s)
    check_cancel_approved(s)
    check_change_approved(s)
    check_reject_and_withdraw(s)
    check_guest_sees_decision(s)
    check_guest_session(s)
    print("PASS: AXON 0.77 routes in part 1: confirmations and aftercare queues and case views for the administrator, "
          "refused to the guest token, an employee and the other tenant; the guest session end refuses the old token; "
          "sales queue: an employee sees a submitted request without an owner depersonalized and cannot open its card, "
          "deal, notes, staff record or transfer before taking it, the summary equals the "
          "queue, «Взять заявку» in the browser makes them the owner, the administrator sees it with another employee "
          "and opens a waiting request without taking it; booking: the administrator confirms it in the card under an "
          "external number, a second confirmation is refused, the summary counts bookings apart, another employee gets 404 and "
          "the other tenant 403, a seeded stalled supplier reserve is listed for review, marked unknown and reconciled; "
          "after submission: the guest asks to cancel, the administrator approves it and moves the deal to «Отказ» with "
          "the prepared reason; the guest changes the dates, confirms the replacement, the administrator approves it "
          "and the queue links «Заменена заявкой №2» and «Замена заявки №1»; a rejected cancellation leaves the request "
          "current; a request withdrawn by the guest leaves the review queue; the guest reads a rejection taken meanwhile "
          "and may ask again; Enter in a date field does not call a person; guest session: a remembered draft comes back "
          "after a reload with its offer and its own dates, another browser gets 403 with the same key, ending the session refuses the old "
          "token and forgets the key, "
          "closed to the other tenant",
          flush=True)
