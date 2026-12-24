"""Browser checks for E03 (due dates, team notes, notifications), E05 (transfer to a colleague, batch, retry)
and E06 (summary equal to the queue, workload, CSV of every page, JSON journal without secrets).

Called from verify.verify after verify_flows.run_all, with the same page and helpers. At this point the user
`employee` is disabled (owner recovery check); employee_b and demo are the enabled staff of Nomad Lab.
"""
import csv
import io
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from uuid import uuid4

from playwright.sync_api import expect

from verify_flows import created_chat, guest_post, relogin

PAST = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()


def get(s, path):
    response = s.page.request.get(s.api_url + path)
    assert response.status == 200, (path, response.status, response.text())
    return response.json()


def member_ids(s):
    return {m["name"]: m["id"] for m in get(s, "part1/team")["members"]}


def membership(s, username, slug):
    return str(s.owner_sql("SELECT m.id FROM axon_membership m JOIN auth_user u ON u.id = m.user_id JOIN axon_organization o "
                           f"ON o.id = m.tenant_id WHERE u.username = '{username}' AND o.slug = '{slug}'")[0][0])


def human_chat(s, cases=1):
    """A web conversation handed over by the guest and taken by the signed-in administrator."""
    chat = s.post("chats", {"profile": "hotel"}).json()
    ids = [chat["case_id"]]
    for _ in range(cases - 1):
        extra = guest_post(s, chat["id"], {"action": "new_case"}, chat["token"])
        assert extra.status == 200, extra.text()
        ids.append(extra.json()["case_id"])
    handed = guest_post(s, chat["id"], {"action": "handoff", "case_id": ids[0]}, chat["token"])
    assert handed.status == 200, handed.text()
    taken = s.post(f"chats/{chat['id']}", {"action": "take", "case_id": ids[0], "event_id": str(uuid4())})
    assert taken.status == 200, taken.text()
    return {**chat, "cases": ids}


def confirmed_chat(s):
    """The guest path in the browser: quote, confirmation, handoff; the administrator takes it."""
    page = s.page
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    s.click("Путь гостя")
    with created_chat(page) as info:
        s.click("Получить расчёт")
    chat = info.value.json()
    s.has("Предложение действует")
    s.click("Подтвердить заявку")
    s.click("Позвать сотрудника")
    s.has("Диалог передан")
    taken = s.post(f"chats/{chat['id']}", {"action": "take", "case_id": chat["case_id"], "event_id": str(uuid4())})
    assert taken.status == 200, taken.text()
    return chat


def deal_state(s, case_id):
    deal = get(s, f"cases/{case_id}/deal")
    return deal["submission_verified"], deal["revision"], deal["case_revision"], deal["stage"]


def complete(s, case_id):
    """Move the deal to its completed stage through the transitions the server offers."""
    for _ in range(4):
        deal = get(s, f"cases/{case_id}/deal")
        if deal["kind"] == "completed":
            return
        option = next((o for o in deal["available"] if o["kind"] == "completed"), None) or \
            next(o for o in deal["available"] if o["kind"] == "open")
        body = {"to": option["to"], "expected_revision": deal["revision"], "expected_case_revision": deal["case_revision"],
                "event_id": str(uuid4()), **({"reason": "Проверка E03"} if option["reason_required"] else {})}
        moved = s.post(f"cases/{case_id}/deal", body)
        assert moved.status == 200, moved.text()
    raise AssertionError("deal did not reach a completed stage")


def queue_rows(s, **filters):
    """Every row of the queue for these filters, over all cursor pages (small pages, so each count spans several)."""
    rows, cursor = [], None
    while True:
        query = {"limit": 7, **filters, **({"cursor": cursor} if cursor else {})}
        page = get(s, "part1/queue?" + urlencode(query))
        rows += page["cases"]
        cursor = page["next"]
        if not cursor:
            return rows


def open_card(s, case_id):
    s.click("Заявки")
    s.page.get_by_label("Профиль").select_option("hotel")
    s.page.get_by_label("Режим").select_option("human")
    s.page.locator(".line").filter(has_text=case_id[:8]).get_by_role("button", name="Открыть").click()
    return s.page.get_by_role("region", name="Срок и заметки команды")


def check_service(s):
    """E03: a note changes neither the confirmation nor the deal; overdue only while the case is open."""
    page, has = s.page, s.has
    chat = confirmed_chat(s)
    case_id = chat["case_id"]
    before = deal_state(s, case_id)
    assert before[0] is True, before
    panel = open_card(s, case_id)
    expect(panel.get_by_text("Срок не задан")).to_be_visible()
    panel.get_by_label("Заметка для команды").fill("Перезвонить гостю после 15:00 — уточнить трансфер")
    panel.get_by_role("button", name="Добавить заметку").click()
    has("Заметка добавлена. Гость её не видит.")
    expect(panel.get_by_text("Перезвонить гостю после 15:00")).to_be_visible()
    assert deal_state(s, case_id) == before, (before, deal_state(s, case_id))
    guest_view = s.page.request.get(s.api_url + f"chats/{chat['id']}", headers={"X-Chat-Token": chat["token"]}).text()
    staff_view = s.page.request.get(s.api_url + f"chats/{chat['id']}?case_id={case_id}").text()
    assert "Перезвонить" not in guest_view and "Перезвонить" not in staff_view
    service = f"part1/cases/{case_id}/service"
    for bad in ("", "я" * 1001):
        refused = s.post(service, {"action": "note", "text": bad, "event_id": str(uuid4())})
        assert refused.status == 400, refused.text()
    panel.get_by_label("Срок заявки").fill("2026-01-05T10:00")
    panel.get_by_role("button", name="Сохранить срок").click()
    has("Срок сохранён.")
    expect(panel.get_by_text("Просрочено ·")).to_be_visible()
    stale = s.post(service, {"action": "due", "due": PAST, "expected": 0})
    assert stale.status == 409 and stale.json()["error"] == "stale_due", stale.text()
    assert case_id in [r["id"] for r in queue_rows(s, profile="hotel", closed="all", overdue=1)]
    assert get(s, "part1/notifications")["overdue"] >= 1
    expect(page.get_by_role("region", name="Уведомления")).to_contain_text("Мои просроченные")
    complete(s, case_id)
    assert get(s, service)["overdue"] is False
    assert deal_state(s, case_id)[0] is True
    closed = closed_human_case(s)
    assert get(s, f"part1/cases/{closed}/service")["overdue"] is False
    overdue_ids = [r["id"] for r in queue_rows(s, profile="hotel", closed="all", overdue=1)]
    assert case_id not in overdue_ids and closed not in overdue_ids, overdue_ids
    return chat


def closed_human_case(s):
    """A taken conversation on a channel thread closed through AXON's own `close`, with a due date in the past."""
    chat = human_chat(s)
    s.owner_sql("INSERT INTO axon_channelthread (id, tenant_id, channel_id, sender, conversation_id) "
                f"SELECT gen_random_uuid(), tenant_id, id, 'guest-e03-closed', '{chat['id']}' FROM axon_channel WHERE id = '{s.channel_id}'")
    seq = get(s, f"chats/{chat['id']}")["channel"]["last_seq"]
    closed = s.post(f"chats/{chat['id']}", {"action": "close", "event_id": str(uuid4()), "expected_seq": seq})
    assert closed.status == 200 and closed.json()["closed_at"], closed.text()
    saved = s.post(f"part1/cases/{chat['case_id']}/service", {"action": "due", "due": PAST, "expected": 0})
    assert saved.status == 200 and saved.json()["due"], saved.text()
    return chat["case_id"]


def check_service_closed_to_others(s, chat):
    service = f"part1/cases/{chat['case_id']}/service"
    relogin(s, "employee_b")
    assert s.page.request.get(s.api_url + service).status == 404
    assert s.post(service, {"action": "note", "text": "чужая", "event_id": str(uuid4())}).status == 404
    relogin(s, "admin2")
    assert s.page.request.get(s.api_url + service).status == 403
    assert s.page.request.get(s.base + f"/api/steppe-hostel/{service}").status == 404
    relogin(s, "demo")


def transfer(s, target, items):
    return s.post("part1/transfers", {"target": target, "items": items})


def item(chat, owner, epoch):
    return {"chat_id": chat["id"], "expected_owner": owner, "expected_epoch": epoch, "event_id": str(uuid4())}


def owner_of(s, chat):
    return next(c for c in get(s, f"part1/transfers?chat={chat['id']}")["conversations"])


def check_transfer_refusals(s, ids, chat):
    """Disabled or foreign target and a stale epoch are refused; nothing moves."""
    state = owner_of(s, chat)
    current = item(chat, state["owner"], state["owner_epoch"])
    disabled = transfer(s, ids["employee"], [current])
    assert disabled.status == 409 and disabled.json()["error"] == "target_unavailable", disabled.text()
    foreign = transfer(s, membership(s, "staff2a", "steppe-hostel"), [current])
    assert foreign.status == 409 and foreign.json()["error"] == "target_unavailable", foreign.text()
    stale = transfer(s, ids["employee_b"], [item(chat, state["owner"], state["owner_epoch"] + 7)]).json()["results"][0]
    assert (stale["ok"], stale["error"], stale["owner_epoch"]) == (False, "stale_owner", state["owner_epoch"]), stale
    assert owner_of(s, chat)["owner_epoch"] == state["owner_epoch"]


def make_stale(s, ids, chat):
    """Two transfers behind the page's back: the owner is the same again, the epoch is not."""
    for target in (ids["employee_b"], ids["demo"]):
        state = owner_of(s, chat)
        moved = transfer(s, target, [item(chat, state["owner"], state["owner_epoch"])]).json()["results"][0]
        assert moved["ok"], moved


def check_batch_in_ui(s, ids, chats):
    """Select three conversations, one goes stale before sending; the retry resends only it, under its key."""
    page = s.page
    sent = []

    def capture(request):
        if request.url.endswith("/part1/transfers") and request.method == "POST":
            sent.append(json.loads(request.post_data))
    page.on("request", capture)
    s.click("Заявки")
    page.get_by_label("Профиль").select_option("hotel")
    page.get_by_label("Режим").select_option("human")
    for chat in chats:
        page.locator(".line").filter(has_text=chat["cases"][0][:8]).get_by_label("Передать разговор").check()
    panel = page.get_by_role("region", name="Передача разговоров")
    expect(panel.get_by_role("heading")).to_have_text("Передача коллеге · 3")
    first = panel.get_by_label("Разговор " + chats[0]["id"][:8])
    expect(first).to_contain_text("№ 1 (" + chats[0]["cases"][0][:8])
    expect(first).to_contain_text("№ 2 (" + chats[0]["cases"][1][:8])
    make_stale(s, ids, chats[2])
    panel.get_by_label("Кому передать").select_option(ids["employee_b"])
    panel.get_by_role("button", name="Передать выбранные").click()
    s.has("Не передано разговоров: 1. Остальные переданы.")
    for chat in chats[:2]:
        expect(panel.get_by_label("Разговор " + chat["id"][:8])).to_contain_text("Передан: employee_b")
    expect(panel.get_by_label("Разговор " + chats[2]["id"][:8])).to_contain_text("Не передан: Владелец диалога уже сменился")
    panel.get_by_role("button", name="Повторить неудавшиеся (1)").click()
    s.has("Все выбранные разговоры переданы.")
    expect(panel.get_by_label("Разговор " + chats[2]["id"][:8])).to_contain_text("Передан: employee_b")
    assert len(sent) == 2 and len(sent[0]["items"]) == 3 and len(sent[1]["items"]) == 1, sent
    original = next(i for i in sent[0]["items"] if i["chat_id"] == chats[2]["id"])
    assert sent[1]["items"][0]["event_id"] == original["event_id"], sent
    replay = transfer(s, ids["employee_b"], sent[0]["items"]).json()["results"]
    assert all(r["ok"] and r.get("duplicate") for r in replay), replay
    page.remove_listener("request", capture)
    page.get_by_role("button", name="Снять выбор").click()


def check_new_and_old_owner(s, ids, chats):
    """The new owner sees and answers every case; the old owners can no longer reply."""
    a, b = chats[0], chats[1]
    demo_reply = s.post(f"chats/{b['id']}", {"action": "reply", "case_id": b["cases"][0], "text": "Ответ", "event_id": str(uuid4())})
    assert demo_reply.status == 403, demo_reply.text()
    history = get(s, f"chats/{a['id']}?case_id={a['cases'][1]}")["changes"]
    assert any(c["payload"]["action"] == "transfer" for c in history), history
    records = s.owner_sql(f"SELECT count(*) FROM axon_audit WHERE topic = 'case.command' AND payload->>'action' = 'transfer' "
                          f"AND payload->>'chat' = '{a['id']}'")
    assert records == [(1,)], records
    relogin(s, "employee_b")
    mine = {r["id"] for r in queue_rows(s, profile="hotel", closed="all", mode="human") if r["assignee"] == ids["employee_b"]}
    assert {*a["cases"], *b["cases"], *chats[2]["cases"]} <= mine, mine
    assert s.page.request.get(s.api_url + f"chats/{a['id']}?case_id={a['cases'][1]}").status == 200
    ok = s.post(f"chats/{b['id']}", {"action": "reply", "case_id": b["cases"][0], "text": "Здравствуйте, я на связи", "event_id": str(uuid4())})
    assert ok.status == 200, ok.text()
    state = owner_of(s, b)
    handoff = item(b, state["owner"], state["owner_epoch"])
    back = transfer(s, ids["demo"], [handoff]).json()["results"][0]
    assert back["ok"], back
    replay = transfer(s, ids["demo"], [handoff]).json()["results"][0]
    assert replay == {"chat_id": b["id"], "ok": True, "duplicate": True}, replay
    late = s.post(f"chats/{b['id']}", {"action": "reply", "case_id": b["cases"][0], "text": "Ещё", "event_id": str(uuid4())})
    assert late.status == 404, late.text()
    foreign = transfer(s, ids["demo"], [item(b, ids["demo"], back["owner_epoch"])]).json()["results"][0]
    assert (foreign["ok"], foreign["error"]) == (False, "not_found") and "owner" not in foreign, foreign
    relogin(s, "admin2")
    assert transfer(s, ids["demo"], [item(a, ids["employee_b"], 0)]).status == 403
    other = s.page.request.get(s.base + f"/api/steppe-hostel/part1/transfers?chat={a['id']}").json()
    assert other == {"conversations": []}, other
    relogin(s, "demo")


def check_transfer(s):
    # `employee` was disabled by the owner recovery check: the team list no longer offers it.
    ids = {**member_ids(s), "employee": membership(s, "employee", "nomad-lab")}
    assert "employee" not in member_ids(s)
    chats = [human_chat(s, cases=2), human_chat(s), human_chat(s)]
    check_transfer_refusals(s, ids, chats[0])
    check_batch_in_ui(s, ids, chats)
    check_new_and_old_owner(s, ids, chats)


def check_counts(s, me):
    """Each summary number equals the number of queue rows for the same filter, over every page."""
    base = {"profile": "hotel", "closed": "all"}
    summary = get(s, "part1/summary?" + urlencode(base))
    rows = queue_rows(s, **base)
    assert summary["total"] == len(rows), (summary["total"], len(rows))
    for stage in summary["by_stage"]:
        if stage["stage"]:
            assert stage["count"] == len(queue_rows(s, **base, deal_stage=stage["stage"])), stage
    for mode, count in summary["by_mode"].items():
        assert count == len(queue_rows(s, **base, mode=mode)), (mode, count)
    assert summary["overdue"] == len(queue_rows(s, **base, overdue=1))
    if summary["role"] == "employee":
        assert summary["workload"] is None
        assert sum(x["count"] for x in summary["by_stage"]) == len([r for r in rows if r["assignee"] == me])
    return summary, rows


def check_summary(s, ids):
    summary, rows = check_counts(s, ids["demo"])
    load = {w["name"]: w for w in summary["workload"]}
    assert load["employee_b"]["cases"] == len([r for r in rows if r["assignee"] == ids["employee_b"]]), load
    offered, confirmed = summary["money"]["offered"], summary["money"]["confirmed"]
    assert offered["count"] >= confirmed["count"] >= 1 and confirmed["totals"], summary["money"]
    pages, seen, cursor = 0, [], None
    while True:
        query = {"profile": "hotel", "closed": "all", "limit": 5, **({"cursor": cursor} if cursor else {})}
        part = get(s, "part1/export/queue?" + urlencode(query))
        body = list(csv.reader(io.StringIO(part["csv"]), delimiter=";"))
        seen += [r[0] for r in (body[1:] if pages == 0 else body)]
        pages, cursor = pages + 1, part["next"]
        if not cursor:
            break
    assert pages >= 3 and len(seen) == len(set(seen)) == summary["total"], (pages, len(seen), summary["total"])
    relogin(s, "employee_b")
    check_counts(s, ids["employee_b"])
    assert s.page.request.get(s.api_url + "part1/journal").status == 403
    relogin(s, "admin2")
    for path in ("part1/summary", "part1/export/queue", "part1/journal"):
        assert s.page.request.get(s.api_url + path).status == 403, path
    relogin(s, "demo")


def download(s, button):
    with s.page.expect_download() as info:
        s.click(button)
    return open(info.value.path(), encoding="utf-8-sig").read()


def check_exports_in_ui(s, case_id):
    """CSV from the summary screen covers the whole queue and neutralizes formulas; the journal hides secrets."""
    page = s.page
    customer = s.owner_sql(f"SELECT customer_id FROM axon_conversation c JOIN axon_case k ON k.conversation_id = c.id WHERE k.id = '{case_id}'")[0][0]
    s.owner_sql(f"UPDATE axon_customer SET name = '=HYPERLINK(\"http://example.invalid\")' WHERE id = '{customer}'")
    s.owner_sql("INSERT INTO axon_audit (id, tenant_id, topic, payload, created_at) SELECT gen_random_uuid(), id, 'part1.e06_probe', "
                "'{\"secret\": \"s3cr3t-e06\", \"nested\": {\"api_token\": \"tok-e06\"}, \"note\": \"видно-e06\"}'::jsonb, now() "
                "FROM axon_organization WHERE slug = 'nomad-lab'")
    s.click("Сводка")
    page.get_by_label("Профиль").select_option("hotel")
    summary = page.get_by_role("region", name="Сводка")
    expect(summary.get_by_role("table", name="Суммы")).to_contain_text("Подтверждено гостем")
    expect(summary.get_by_role("table", name="Нагрузка")).to_contain_text("employee_b")
    total = get(s, "part1/summary?profile=hotel&closed=all")["total"]
    rows = list(csv.reader(io.StringIO(download(s, "Скачать CSV очереди")), delimiter=";"))
    assert rows[0][0] == "Заявка" and len(rows) - 1 == total, (rows[0], len(rows), total)
    line = next(r for r in rows if r[0] == case_id)
    assert line[7] == "'=HYPERLINK(\"http://example.invalid\")", line
    s.has(f"Выгружено строк: {total}.")
    expected = s.owner_sql("SELECT count(*) FROM axon_audit a JOIN axon_organization o ON o.id = a.tenant_id WHERE o.slug = 'nomad-lab'")[0][0]
    text = download(s, "Скачать журнал JSON")
    journal = json.loads(text)
    assert len(journal["records"]) == expected, (len(journal["records"]), expected)
    assert "s3cr3t-e06" not in text and "tok-e06" not in text and "видно-e06" in text
    assert len({r["id"] for r in journal["records"]}) == expected


def check_login_field(s):
    """C02: the login is a text field; the stand accounts are only a hint."""
    s.click("Выйти")
    field = s.page.get_by_label("Учётная запись")
    expect(field).to_have_attribute("list", "stand-accounts")
    assert s.page.locator("#stand-accounts option").count() == 6
    field.fill("nobody")
    s.page.locator("input[type=password]").fill("wrong-password")
    s.click("Войти")
    s.has("Недостаточно прав или неверный пароль.")
    s.login("demo")
    expect(s.page.get_by_role("button", name="Выйти")).to_be_visible()


def run_p2(s):
    relogin(s, "demo")
    check_login_field(s)
    ids = member_ids(s)
    chat = check_service(s)
    check_service_closed_to_others(s, chat)
    check_transfer(s)
    check_summary(s, ids)
    check_exports_in_ui(s, chat["case_id"])
    print("PASS: E03 note leaves submission_verified and the deal revision unchanged, never reaches the guest or the "
          "correspondence, 1000-character limit, due date set in the card, stale due refused, overdue in queue filter and "
          "notifications, completed and closed cases with a past due date are not overdue, notes closed to another employee "
          "(404) and tenant (403/404); E05 disabled and foreign target refused, stale epoch refused without change, batch of "
          "three with one stale: two transferred, retry resends only the failed one under its original key, replay is "
          "idempotent (a former owner's replay reveals nothing), the new owner sees all cases incl. the second case of a two-case conversation and replies, the old "
          "owner (admin 403, employee 404) cannot reply, an employee hands over own dialogue only, transfer audit and case "
          "history, closed to the other tenant; E06 summary counts equal the queue over all pages per stage, mode and "
          "overdue for admin and employee, workload for admin only, offers apart from confirmed, CSV export over all pages "
          "with formula cells neutralized, JSON journal complete and without secrets, closed to employee and other tenant; "
          "C02 login is a text field with a hint list", flush=True)
