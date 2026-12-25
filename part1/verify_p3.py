"""Browser checks for E01 (a conversation created by an employee), E04 (customer directory and editor, team and
the last-administrator rule), section 5.3 accessibility, and the fixes after the reviews of earlier packages.

Called from verify.verify after verify_p2.run_p2 with the same page and helpers (and alone with
PART1_VERIFY_ONLY=p3 while debugging). employee_b and demo are the enabled staff of Nomad Lab here.
"""
import re
from uuid import uuid4

from playwright.sync_api import expect

from verify_flows import guest_post, relogin
from verify_p2 import get, membership

WIDTHS = (390, 768, 1366, 1440)


def intake(s, body, **over):
    return s.post("part1/intake", {"profile": "hotel", "source": "phone", "facts": {}, "event_id": str(uuid4()),
                                   **body, **over})


def ok(response):
    assert response.status == 200, (response.status, response.text())
    return response.json()


def refused(response, status, code=None):
    assert response.status == status, (response.status, response.text())
    if code:
        assert response.json()["error"] == code, response.text()
    return response.json() if response.headers.get("content-type", "").startswith("application/json") else None


def focus_inside(page, label):
    """Wait until the focus has moved into the named form or panel (it moves there by itself on opening)."""
    try:
        page.wait_for_function("label => [...document.querySelectorAll('[aria-label]')]"
                               ".some(el => el.getAttribute('aria-label') === label && el.contains(document.activeElement))",
                               arg=label, timeout=5000)
    except Exception:
        where = page.evaluate("(document.activeElement?.outerHTML || 'none').slice(0, 200)")
        raise AssertionError(f"focus is not inside «{label}»: {where}") from None


def adults_label(s):
    return next(f["title"] for f in get(s, "part1/intake?profile=hotel")["fields"] if f["id"] == "adults")


def open_intake_form(s):
    page = s.page
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    s.click("Новое обращение")
    form = page.get_by_role("form", name="Новое обращение от имени клиента")
    expect(form).to_be_visible()
    return form


def create_in_ui(s, name):
    """E01 in the browser: Escape closes the form back to its button, then a request taken at the desk."""
    page = s.page
    form = open_intake_form(s)
    focus_inside(page, "Новое обращение от имени клиента")
    page.keyboard.press("Escape")
    expect(form).to_have_count(0)
    expect(page.get_by_role("button", name="Новое обращение")).to_be_focused()
    form = open_intake_form(s)
    form.get_by_label("Имя клиента").fill(name)
    form.get_by_label("Контакт клиента").fill(name + "@example.invalid")
    form.get_by_label("Источник").select_option("visit")
    form.get_by_label(adults_label(s)).fill("2")
    form.get_by_label("Комментарий сотрудника").fill("Пришёл на ресепшен")
    with page.expect_response(lambda r: r.url.endswith("/part1/intake") and r.request.method == "POST") as info:
        form.get_by_role("button", name="Создать обращение").click()
    created = info.value.json()
    assert info.value.status == 200, created
    s.has("Обращение создано и закреплено за вами")
    record = page.get_by_role("region", name="Создано сотрудником")
    expect(record).to_contain_text("Источник: Визит")
    expect(record).to_contain_text("Автор: demo")
    expect(record).to_contain_text("Подана редакция 1")
    return created


def check_created_record(s, created):
    case = created["case_id"]
    record = get(s, f"part1/intake/{case}")
    assert record["staff"] and record["author"] == "demo" and record["source"] == "visit" and record["customer_new"], record
    assert (record["revision"], record["submitted_revision"], record["needs_resubmission"]) == (1, 1, False), record
    assert record["facts"] == {"adults": 2} and record["comment"] == "Пришёл на ресепшен", record
    chat = get(s, f"chats/{record['chat_id']}?case_id={case}")
    assert chat["mode"] == "human" and chat["owner"] == membership(s, "demo", "nomad-lab"), chat
    # A staff snapshot is not the guest's submission: completion stays closed.
    assert get(s, f"cases/{case}/deal")["submission_verified"] is False
    rows = s.owner_sql("SELECT payload->>'source', payload->>'action' FROM axon_audit WHERE topic = 'case.command' "
                       f"AND payload->>'case' = '{case}' ORDER BY created_at")
    assert ("visit", "staff_intake") in [tuple(r) for r in rows], rows
    return record


def check_amend_in_ui(s, case):
    """A significant change needs a new submission; the submitted snapshot stays until then."""
    page = s.page
    record = page.get_by_role("region", name="Создано сотрудником")
    record.get_by_role("button", name="Исправить данные").click()
    fix = page.get_by_role("form", name="Исправление данных обращения")
    focus_inside(page, "Исправление данных обращения")
    page.keyboard.press("Escape")
    expect(fix).to_have_count(0)
    expect(record.get_by_role("button", name="Исправить данные")).to_be_focused()
    record.get_by_role("button", name="Исправить данные").click()
    fix.get_by_label(adults_label(s)).fill("3")
    fix.get_by_label("Причина исправления").fill("Гость перезвонил")
    fix.get_by_role("button", name="Сохранить исправление").click()
    expect(record).to_contain_text("нужна новая подача")
    state = get(s, f"part1/intake/{case}")
    assert state["needs_resubmission"] and state["submitted_facts"] == {"adults": 2} and state["facts"] == {"adults": 3}, state
    record.get_by_role("button", name="Подать заново").click()
    expect(record).to_contain_text("Подана редакция 2")
    state = get(s, f"part1/intake/{case}")
    assert (state["revision"], state["submitted_revision"], state["needs_resubmission"]) == (2, 2, False), state


def check_intake_refusals(s, created, record):
    case, customer = created["case_id"], created["customer"]
    amend = {"action": "amend", "expected": 1, "facts": {"adults": 4}, "comment": "", "reason": "x"}
    refused(s.post(f"part1/intake/{case}", {**amend, "event_id": str(uuid4())}), 409, "stale_intake")
    same = {**amend, "expected": 2, "facts": {"adults": 3}, "comment": record["comment"]}
    body = refused(s.post(f"part1/intake/{case}", {**same, "event_id": str(uuid4())}), 409, "intake_unchanged")
    assert body["detail"].startswith("Изменений нет"), body
    for bad in ({"facts": {"adults": 99}}, {"facts": {"unknown": 1}}, {"source": "email"}, {"customer": {"name": " "}}):
        refused(intake(s, {"customer": {"name": "x"}, **bad}), 400)
    # Idempotency: the same key and body answer again, another body under that key is refused.
    key = str(uuid4())
    first = ok(intake(s, {"customer": {"name": "Повтор P3"}}, event_id=key))
    again = ok(intake(s, {"customer": {"name": "Повтор P3"}}, event_id=key))
    assert again["duplicate"] and again["case_id"] == first["case_id"], again
    refused(intake(s, {"customer": {"name": "Другое тело"}}, event_id=key), 409, "event_collision")
    # A second open case of the same customer and profile is reported, and created only when confirmed.
    body = refused(intake(s, {"customer": {"id": str(customer)}}), 409, "open_case_exists")
    assert "уже есть открытая заявка" in body["detail"], body
    second = ok(intake(s, {"customer": {"id": str(customer)}, "allow_duplicate": True}))
    assert second["case_id"] != case
    return second


def check_duplicate_in_ui(s):
    """The warning about a second open case belongs to that customer: choosing another one withdraws it."""
    page = s.page
    form = open_intake_form(s)
    form.get_by_role("radio", name="Клиент из справочника").check()
    form.get_by_label("Поиск клиента").fill("Гость стойки P3")
    form.get_by_role("button", name="Найти клиента").click()
    form.get_by_role("radio", name=re.compile("Гость стойки P3")).first.check()
    form.get_by_role("button", name="Создать обращение").click()
    warning = page.get_by_role("alertdialog", name="Уже есть открытая заявка")
    expect(warning).to_be_visible()
    form.get_by_role("radio", name="Новый клиент").check()
    expect(warning).to_have_count(0)
    focus_inside(page, "Новое обращение от имени клиента")
    page.keyboard.press("Escape")
    expect(form).to_have_count(0)


def check_intake_closed_to_others(s, created, token_chat):
    case, customer = created["case_id"], created["customer"]
    guest = s.page.request.get(s.api_url + "part1/intake?profile=hotel", headers={"X-Chat-Token": token_chat["token"]})
    assert guest.status == 403, guest.status
    relogin(s, "employee_b")
    refused(s.page.request.get(s.api_url + f"part1/intake/{case}"), 404)
    refused(intake(s, {"customer": {"id": str(customer)}, "allow_duplicate": True}), 404)
    own = ok(intake(s, {"customer": {"name": "Клиент сотрудника P3", "contact": "staff-b-p3@example.invalid"}}))
    chat = get(s, f"chats/{own['chat_id']}?case_id={own['case_id']}")
    assert chat["owner"] == membership(s, "employee_b", "nomad-lab"), chat
    relogin(s, "admin2")
    refused(s.page.request.get(s.api_url + f"part1/intake/{case}"), 403)
    refused(s.page.request.get(s.api_url + "part1/intake?profile=hotel"), 403)
    relogin(s, "demo")
    return own


def check_staff_intake(s):
    created = create_in_ui(s, "Гость стойки P3")
    record = check_created_record(s, created)
    check_amend_in_ui(s, created["case_id"])
    second = check_intake_refusals(s, created, record)
    check_duplicate_in_ui(s)
    token_chat = s.post("chats", {"profile": "hotel"}).json()
    own = check_intake_closed_to_others(s, created, token_chat)
    return created, second, own


def directory(s, q):
    return get(s, "part1/customers?q=" + q)["customers"]


def check_directory_api(s, created, own):
    mine = next(c for c in directory(s, "Гость стойки P3") if c["id"] == str(created["customer"]))
    assert mine["contact"] == "Гость стойки P3@example.invalid" and mine["editable"] and mine["cases"] == 2, mine
    staff = next(c for c in directory(s, "Клиент сотрудника P3"))
    assert staff["contact_visible"], staff
    # The administrator opens a second case of the employee's customer: the employee no longer holds every case.
    ok(intake(s, {"customer": {"id": staff["id"]}, "allow_duplicate": True}))
    relogin(s, "employee_b")
    assert directory(s, "Гость стойки P3") == []
    seen = directory(s, "Клиент сотрудника P3")
    # Nothing derived from a hidden contact: no version digest either (it could be brute-forced with the name).
    assert len(seen) == 1 and not seen[0]["contact_visible"] and seen[0]["contact"] is None and not seen[0]["editable"], seen
    assert seen[0]["version"] is None, seen
    edit = {"name": "Новое имя", "contact": None, "expected": "0" * 16}
    body = refused(s.post(f"part1/customers/{seen[0]['id']}", edit), 409, "contact_restricted")
    assert body["detail"].startswith("Контакт этого клиента виден только"), body
    refused(s.post(f"part1/customers/{created['customer']}", {**edit, "expected": mine["version"]}), 404)
    assert s.page.request.get(s.api_url + "part1/customers?q=" + "x" * 101).status == 400
    relogin(s, "admin2")
    refused(s.page.request.get(s.api_url + "part1/customers"), 403)
    relogin(s, "demo")
    return mine


def check_directory_ui(s, entry):
    page = s.page
    s.click("Клиенты")
    region = page.get_by_role("region", name="Справочник клиентов")
    region.get_by_label("Поиск клиента").fill("Гость стойки P3")
    region.get_by_role("button", name="Найти").click()
    change = region.get_by_role("button", name="Изменить клиента Гость стойки P3")
    change.click()
    editor = page.get_by_role("form", name="Редактор клиента Гость стойки P3")
    expect(editor.get_by_label("Имя клиента")).to_be_focused()
    page.keyboard.press("Escape")
    expect(editor).to_have_count(0)
    expect(change).to_be_focused()
    change.click()
    editor.get_by_label("Имя клиента").fill("Гость стойки P3 Иванов")
    editor.get_by_role("button", name="Сохранить").click()
    s.has("Данные клиента сохранены.")
    expect(region).to_contain_text("Гость стойки P3 Иванов")
    stale = {"name": "Другое имя", "contact": None, "expected": entry["version"]}
    body = refused(s.post(f"part1/customers/{entry['id']}", stale), 409, "stale_customer")
    assert "в другой вкладке" in body["detail"], body
    now = get(s, f"part1/customers/{entry['id']}")
    same = {"name": now["name"], "contact": now["contact"], "expected": now["version"]}
    refused(s.post(f"part1/customers/{entry['id']}", same), 409, "customer_unchanged")
    audit = s.owner_sql("SELECT payload::text FROM axon_audit WHERE topic = 'part1.customer_edit' "
                        f"AND payload->>'customer' = '{entry['id']}'")
    assert audit and all("Иванов" not in row[0] for row in audit), audit


def check_team_api(s):
    team = get(s, "part1/members")
    names = {m["name"]: m for m in team["members"]}
    assert team["writable"] is False and names["demo"]["role"] == "admin" and names["demo"]["me"], team
    assert team["active_admins"] == 1, team
    body = refused(s.post("part1/members/check", {"member": names["demo"]["id"], "action": "disable"}), 409, "last_admin")
    assert "не останется ни одного действующего администратора" in body["detail"], body
    refused(s.post("part1/members/check", {"member": names["demo"]["id"], "action": "role", "role": "employee"}), 409,
            "last_admin")
    allowed = ok(s.post("part1/members/check", {"member": names["employee_b"]["id"], "action": "disable"}))
    assert allowed["applied"] is False and allowed["command"].endswith("--org nomad-lab disable employee_b"), allowed
    still = s.owner_sql("SELECT m.enabled FROM axon_membership m JOIN auth_user u ON u.id = m.user_id "
                        f"WHERE u.username = 'employee_b' AND m.id = '{names['employee_b']['id']}'")
    assert still == [(True,)], still
    refused(s.post("part1/members/check", {"member": str(uuid4()), "action": "disable"}), 404)
    relogin(s, "employee_b")
    refused(s.page.request.get(s.api_url + "part1/members"), 403)
    relogin(s, "admin2")
    refused(s.page.request.get(s.api_url + "part1/members"), 403)
    relogin(s, "demo")


def check_team_ui(s):
    page = s.page
    s.click("Команда")
    disable = page.get_by_role("button", name="Отключить: demo")
    disable.click()
    result = page.get_by_role("alert", name="Результат проверки изменения")
    expect(result).to_contain_text("не останется ни одного действующего администратора")
    focus_inside(page, "Результат проверки изменения")
    page.keyboard.press("Escape")
    expect(result).to_have_count(0)
    expect(disable).to_be_focused()
    page.get_by_role("button", name="Отключить: employee_b").click()
    expect(page.get_by_role("status", name="Результат проверки изменения")).to_contain_text("team_admin.py --org nomad-lab")


def check_operator_command(s):
    """The operator applies a change under the owner's credentials with the same rule and a journal record."""
    import team_admin
    from axon.core.common import Conflict
    with s.owner_sql.connect() as db:
        try:
            team_admin.apply_change(db, "steppe-hostel", "admin2", "disable")
            raise AssertionError("the last administrator of Steppe Hostel was disabled")
        except Conflict as error:
            assert str(error) == "last_admin", error
        changed = team_admin.apply_change(db, "steppe-hostel", "staff2b", "disable")
        assert changed["enabled"] is False, changed
    row = s.owner_sql("SELECT m.enabled FROM axon_membership m JOIN auth_user u ON u.id = m.user_id JOIN "
                      "axon_organization o ON o.id = m.tenant_id WHERE u.username = 'staff2b' AND o.slug = 'steppe-hostel'")
    assert row == [(False,)], row
    with s.owner_sql.connect() as db:
        team_admin.apply_change(db, "steppe-hostel", "staff2b", "enable")
    journal = s.owner_sql("SELECT payload->>'action', payload::text FROM axon_audit WHERE topic = 'part1.team' "
                          "ORDER BY created_at")
    assert [r[0] for r in journal][-2:] == ["disable", "enable"], journal


def overflow(page):
    return page.evaluate("document.documentElement.scrollWidth - window.innerWidth")


def check_widths(s):
    """5.3: no horizontal scrolling at 390, 768, 1366 and 1440 pixels on the main screens."""
    page = s.page
    screens = ("Заявки", "Клиенты", "Сводка", "Каналы", "Команда")
    try:
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 900})
            for screen in screens:
                s.click(screen)
                page.wait_for_load_state("networkidle")
                assert overflow(page) <= 1, (width, screen, overflow(page))
            s.click("Заявки")
            page.get_by_label("Профиль").select_option("hotel")
            page.get_by_role("region", name="Очередь").get_by_role("button", name="Открыть").first.click()
            expect(page.get_by_role("region", name="Срок и заметки команды")).to_be_visible()
            assert overflow(page) <= 1, (width, "card", overflow(page))
        s.click("Выйти")
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 900})
            assert overflow(page) <= 1, (width, "login", overflow(page))
    finally:
        page.set_viewport_size({"width": 1366, "height": 850})
    s.login("demo")
    expect(page.get_by_role("button", name="Выйти")).to_be_visible()


def tab_to(page, matches, limit=250):
    """Press Tab until the focused element satisfies `matches` (a JS predicate on el); fails if never reached."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        if page.evaluate(f"(el => {matches})(document.activeElement)"):
            return
    raise AssertionError("not reachable with Tab: " + matches)


def check_keyboard(s, case_id):
    """5.3: open a case and choose a transition with the keyboard only; Escape returns focus; focus is visible."""
    page = s.page
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    page.get_by_label("Режим").select_option("human")
    page.locator("body").focus()
    tab_to(page, f"el.textContent === 'Открыть' && el.closest('.line')?.textContent.includes('{case_id[:8]}')")
    outline = page.evaluate("getComputedStyle(document.activeElement).outlineStyle")
    assert outline not in ("none", ""), outline
    page.keyboard.press("Enter")
    expect(page.get_by_role("region", name="Создано сотрудником")).to_be_visible()
    tab_to(page, "el.closest('.transitions') !== null && el.tagName === 'BUTTON'")
    chosen = page.evaluate("document.activeElement.textContent")
    page.keyboard.press("Enter")
    confirm = page.get_by_role("form", name="Подтверждение перехода")
    expect(confirm).to_be_visible()
    focus_inside(page, "Подтверждение перехода")
    page.keyboard.press("Escape")
    expect(confirm).to_have_count(0)
    page.wait_for_function("text => document.activeElement?.textContent === text", arg=chosen, timeout=5000)


def check_status_text(s):
    """5.3: a coloured state always carries words, never colour alone."""
    empty = s.page.evaluate("""[...document.querySelectorAll('.status, .overdue, .bad, .error')]
        .filter(el => el.offsetParent !== null && !el.textContent.trim()).length""")
    assert empty == 0, empty


def check_unconfirmed_contact(s):
    """Review fix: a v1 contact typed by the guest before any accepted request is shown as unconfirmed."""
    chat = s.post("chats", {"profile": "hotel"}).json()
    # Hotel is a v1 sales profile: the guest's fields arrive with a quote request (no accepted request yet).
    fields = {"category": "Twin", "adults": 2, "rooms": 1, "children_ages": "none", "contact": "typed-p3@example.invalid"}
    typed = guest_post(s, chat["id"], {"action": "quote", "case_id": chat["case_id"], "fields": fields}, chat["token"])
    assert typed.status == 200, typed.text()
    assert guest_post(s, chat["id"], {"action": "handoff", "case_id": chat["case_id"]}, chat["token"]).status == 200
    taken = s.post(f"chats/{chat['id']}", {"action": "take", "case_id": chat["case_id"], "event_id": str(uuid4())})
    assert taken.status == 200, taken.text()
    detail = get(s, f"chats/{chat['id']}?case_id={chat['case_id']}")
    assert detail["contact_source"] != "case" and detail["fields"]["contact"] == "typed-p3@example.invalid", detail
    page = s.page
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    page.get_by_label("Режим").select_option("human")
    page.locator(".line").filter(has_text=chat["case_id"][:8]).get_by_role("button", name="Открыть").click()
    s.has("Неподтверждённый контакт")
    s.has("typed-p3@example.invalid")
    # Review fix: the guest's token does not open the staff form of the case.
    form = page.request.get(s.api_url + f"part1/chats/{chat['id']}/form", headers={"X-Chat-Token": chat["token"]})
    assert form.status in (403, 404) and "fields" not in form.text(), (form.status, form.text())


def run_p3(s):
    relogin(s, "demo")
    created, second, own = check_staff_intake(s)
    entry = check_directory_api(s, created, own)
    check_directory_ui(s, entry)
    check_team_api(s)
    check_team_ui(s)
    check_operator_command(s)
    check_unconfirmed_contact(s)
    check_keyboard(s, created["case_id"])
    check_status_text(s)
    check_widths(s)
    print("PASS: E01 staff intake in the browser for a new customer (source, author, history record, first submission, "
          "Escape returns to the opener), the creator owns the conversation, completion stays closed without the guest's "
          "submission, a significant correction needs a new submission while the submitted snapshot stays, stale and "
          "unchanged corrections refused, field bounds, idempotent key and collision, a second open case only when "
          "confirmed and withdrawn when another customer is chosen, closed to the guest token, another employee (404) "
          "and tenant (403); E04 directory by role with no version digest of a hidden contact, the "
          "core's contact rule on read and write (contact_restricted), editor with Escape, stale and unchanged edits "
          "refused, audit without values, closed to the other tenant; team listing for the administrator only, the "
          "last-administrator rule on the page and in the operator command, a real disable/enable by the operator with a "
          "journal record; 5.3 no horizontal scroll at 390/768/1366/1440 on queue, card, customers, summary, channels, "
          "team and login, keyboard path to a case and a transition with Escape returning focus, visible focus, coloured "
          "states carry text; review fixes: unconfirmed v1 contact shown, guest token refused on the staff form",
          flush=True)
