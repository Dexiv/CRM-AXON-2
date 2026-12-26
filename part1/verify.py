"""Browser smoke test for a fresh disposable instance only."""
import json
import os
from copy import deepcopy
from urllib.parse import quote
from uuid import uuid4
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from verify_flows import Stand, run_all
from verify_p2 import run_p2
from verify_p3 import run_p3
from verify_p4 import run_p4
from verify_p5 import run_p5
from verify_p6 import run_p6


def verify(url, pin, owner_sql):
    out = Path(__file__).resolve().parent / "checks"
    out.mkdir(exist_ok=True)
    # The process verifier owns its own Playwright sync context. Start before the
    # shared historical context so the selector is reproducible in check_all.
    if os.environ.get("PART1_VERIFY_ONLY") == "process":
        from verify_process_editor_ui import run_ui
        run_ui(url, pin, str(out / "stage7-process-rehearsal.png"))
        return
    if os.environ.get("PART1_VERIFY_ONLY") == "channel_config":
        from unittest.mock import patch
        from axon.channels import http
        from verify_channel_config_ui import run_ui
        with patch.object(http, "setting", return_value=""):
            run_ui(url, pin, str(out / "stage8-channel-config-conflict.png"))
        return
    exe = next((Path(os.environ["LOCALAPPDATA"]) / "ms-playwright").glob(
        "chromium_headless_shell-*/*/chrome-headless-shell.exe"))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(exe))
        context = browser.new_context(viewport={"width": 1366, "height": 850}, locale="ru-RU")
        page = context.new_page()
        page.set_default_timeout(4500)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        api_url = url.split("/part1/")[0] + "/api/nomad-lab/"

        def post(path, body):
            token = next(c['value'] for c in page.context.cookies()
                         if c['name'] == 'axon_part1_csrf')
            return page.request.post(api_url + path, data=body, headers={'X-CSRFToken': token})

        def click(text):
            page.get_by_role("button", name=text, exact=True).click()

        def has(text):
            expect(page.get_by_text(text, exact=False).first).to_be_visible(timeout=5000)

        def login(username):
            page.locator("input[name=username]").fill(username)
            page.locator("input[type=password]").fill(pin)
            click("Войти")

        def guest():
            click("Путь гостя")
            click("Получить расчёт")
            has("Предложение действует")
            click("Подтвердить заявку")
            click("Позвать сотрудника")
            has("Диалог передан")

        try:
            login("demo")
            has("Действует v2")
            base = url.split("/part1/")[0]
            only = os.environ.get("PART1_VERIFY_ONLY")
            if only in ("p3", "p4", "p5", "p6", "nomad", "availability", "concierge", "locale", "quote", "calendar", "room_nights", "handoff", "customers", "summary", "operator", "workspace_journey", "security", "operations"):
                # Debugging shortcut for the last blocks; check_all.py and the full run never set it.
                from verify_workspace_ui import run_nomad
                from verify_availability_ui import run as run_availability
                from verify_concierge_ui import run as run_concierge
                from verify_locale_ui import run_locale
                from verify_quote_ux import run_quote_ux
                if only in ("calendar", "room_nights", "handoff", "customers", "summary", "operator", "workspace_journey", "security", "operations"):
                    if only == "calendar":
                        from verify_calendar_ui import run as run_stage6
                    elif only == "room_nights":
                        from verify_room_nights_ui import run as run_stage6
                    elif only == "handoff":
                        from verify_handoff_ui import run as run_stage6
                    elif only == "customers":
                        from verify_customer_journey import run as run_stage6
                    elif only == "summary":
                        from verify_summary_actions import run as run_stage6
                    elif only=="operator":
                        from verify_operator_ui import run as run_stage6
                    elif only=="security":
                        from verify_security_ui import run as run_stage6
                    elif only=="operations":
                        from verify_operations_ui import run as run_stage6
                    else:
                        from verify_workspace_journey import run as run_stage6
                    run_stage6(Stand(page=page, context=context, url=url, api_url=api_url, base=base, post=post, click=click,
                                       has=has, login=login, owner_sql=owner_sql, channel_id=""))
                    assert not errors, errors
                    return
                block = {"p3": run_p3, "p4": run_p4, "p5": run_p5, "p6": run_p6,
                         "nomad": run_nomad, "availability": run_availability, "concierge": run_concierge, "locale": run_locale, "quote": run_quote_ux}[only]
                block(Stand(page=page, context=context, url=url, api_url=api_url, base=base, post=post, click=click,
                            has=has, login=login, owner_sql=owner_sql, channel_id=""))
                assert not errors, errors
                return
            mine = page.request.get(base + "/api/part1/memberships").json()["memberships"]
            assert [(m["slug"], m["role"]) for m in mine] == [("nomad-lab", "admin"), ("steppe-hostel", "employee")], mine
            page.get_by_label("Организация").select_option("steppe-hostel")
            has("Пока нет доступных обращений")
            assert page.locator("nav").get_by_text("Бизнес-процесс").count() == 0
            assert page.request.get(base + "/api/steppe-hostel/profiles/hotel").status == 403
            page.get_by_label("Организация").select_option("nomad-lab")
            has("Действует v2")
            click("Путь гостя")
            expect(page.get_by_role("combobox", name="Категория").locator("option")).to_have_count(3)
            page.get_by_role("combobox", name="Категория").select_option("Family")
            click("Получить расчёт")
            has("Предложение не найдено")
            page.get_by_role("combobox", name="Категория").select_option("Twin")
            click("Бизнес-процесс")
            profile_revision = page.request.get(api_url+"profiles/hotel").json()["revision"]
            guest()
            click("Бизнес-процесс")
            has("Действует v2")
            click("Далее")
            expect(page.locator("article h2")).to_have_text("Каталог")
            price = page.get_by_label("Цена за ночь, KGS").first
            price.fill("0")
            price.press("Enter")
            has("изменено")
            click("Далее")
            has("Что исправить: Каталог: цена должна быть больше нуля")
            expect(page.locator("article h2")).to_have_text("Каталог")
            price.fill("4800")
            price.press("Enter")
            click("Вернуть опубликованный процесс")
            expect(page.get_by_label("Цена за ночь, KGS").first).to_have_value("5000.00")
            click("Далее")
            expect(page.locator("article h2")).to_have_text("Поля")
            category = page.get_by_role("region", name="Поле Категория")
            expect(category.get_by_text("Используется тарифом").first).to_be_visible()
            assert category.get_by_role("button", name="Удалить значение Twin").count() == 0
            page.get_by_label("Новое поле").fill("Пожелания к номеру")
            click("Добавить поле")
            click("Далее")
            expect(page.locator("article h2")).to_have_text("Этапы")
            page.once("dialog", lambda d: d.accept())
            click("Загрузить сохранённый черновик")
            expect(page.locator("article h2")).to_have_text("Этапы")
            page.get_by_role("button", name="Удалить", exact=True).nth(2).click()
            has("Вместе с ним будут удалены переходы")
            page.keyboard.press("Escape")
            expect(page.get_by_text("Вместе с ним будут удалены переходы")).to_have_count(0)
            page.get_by_label("Новый этап").fill("Проверка оплаты")
            click("Добавить этап")
            click("Далее")
            expect(page.locator("article h2")).to_have_text("Переходы")
            click("Далее")
            has("Что исправить: До этапов «Проверка оплаты» нельзя дойти")
            expect(page.locator("article h2")).to_have_text("Переходы")
            page.once("dialog", lambda d: d.accept())
            click("Загрузить сохранённый черновик")
            click("Прямой редактор")
            page.get_by_label("Новый этап").fill("Сирота")
            click("Добавить этап")
            has("изменено")
            click("Сохранить черновик")
            has("Что исправить: До этапов «Сирота» нельзя дойти")
            expect(page.locator(".issue")).to_have_count(1)
            assert page.request.get(api_url+"profiles/hotel").json()["revision"] == profile_revision
            page.once("dialog", lambda d: d.accept())
            click("Загрузить сохранённый черновик")
            click("Пошаговый мастер")
            click("1. Профиль")
            for _ in range(5):
                click("Далее")
            expect(page.locator("article h2")).to_have_text("Права")
            page.get_by_label("Права на переход В работе → Обработаны").select_option("admin")
            click("Сохранить и проверить маршруты")
            has("Другой маршрут")
            has("Набор ещё не согласован")
            assert page.get_by_role("button", name="К публикации").is_disabled()
            click("Подтвердить набор")
            has("Набор сценариев сохранён, версия 1")
            stale = post("part1/hotel/scenarios", {"version": 0, "scenarios": []})
            assert stale.status == 409 and stale.json()["error"] == "stale_scenarios", stale.text()
            click("6. Права")
            page.get_by_label("Права на переход Ожидание → Обработаны").select_option("admin")
            click("Сохранить и проверить маршруты")
            has("Путь потерян")
            has("Нарушены обязательные сценарии: Сотрудник · подтверждено")
            has("не доказывает")
            has("Закрылись: Ожидание → Обработаны")
            mine = page.request.get(api_url+"profiles/hotel").json()
            outdated = post("part1/hotel/compare", {"revision": mine["revision"] - 1, "active": mine["active"], "version": 1})
            assert outdated.status == 409 and outdated.json()["error"] == "stale_draft", outdated.text()
            for expected_block in (2, 3, 4):
                assert page.locator("section.check").nth(expected_block).get_by_role("button").count() == 0
            assert page.get_by_role("button", name="К публикации").is_disabled()
            profile = page.request.get(api_url+"profiles/hotel").json()
            command = {"action": "publish", "revision": profile["revision"]}
            rejected = post("profiles/hotel", command)
            assert rejected.status == 409 and rejected.json()["error"] == "required_route"
            assert page.request.get(api_url+"profiles/hotel").json()["active"] == 2
            renamed = deepcopy(profile["config"])
            renamed["pipeline"]["stages"][1]["title"] = "Обработка"
            dry = post("profiles/hotel", {**command, "action": "check", "config": renamed})
            assert dry.status == 200 and dry.json()["ok"] is True, dry.text()
            loop = deepcopy(profile["config"])
            loop["pipeline"]["transitions"][0]["to"] = loop["pipeline"]["transitions"][0]["from"]
            refused = post("profiles/hotel", {**command, "action": "check", "config": loop}).json()
            assert refused["ok"] is False and refused["error"].startswith("pipeline.transitions[0]"), refused
            orphan = deepcopy(profile["config"])
            orphan["pipeline"]["stages"].append({"id": "orphan", "title": "Сирота", "kind": "open"})
            stranded = post("profiles/hotel", {**command, "action": "check", "config": orphan}).json()
            assert stranded == {"ok": False, "error": "pipeline.unreachable", "stages": ["orphan"],
                                "revision": profile["revision"]}, stranded
            assert {f["id"] for f in profile["public_fields"]} >= {"category", "adults"}
            priced = deepcopy(profile["config"])
            priced["catalog"]["rate-a"]["nightly"] = "5100.00"
            extra = {"id": "custom_wish", "title": "Пожелания", "type": "text", "required": [], "max_length": 200}
            priced["profile"]["fields"].append(extra)
            accepted = post("profiles/hotel", {**command, "action": "check", "config": priced}).json()
            assert accepted["ok"] is True and "custom_wish" not in {f["id"] for f in accepted["public_fields"]}, accepted
            stripped = deepcopy(profile["config"])
            stripped["profile"]["fields"] = [f for f in stripped["profile"]["fields"] if f["id"] != "adults"]
            assert post("profiles/hotel", {**command, "action": "check", "config": stripped}).json()["ok"] is False
            assert profile["contract"]["check_in"]["required"] == ["quote", "request", "search"]
            assert "contact" not in {f["id"] for f in profile["public_fields"]}
            assert profile["published"]["initial"] == "new"
            hidden = deepcopy(profile["config"])
            hidden["profile"]["title"] = "Другая отрасль"
            outside = post("profiles/hotel", {**command, "action": "save", "config": hidden})
            assert outside.status == 400 and "funnel.hidden" in outside.json()["detail"], outside.text()
            assert page.request.get(api_url+"profiles/hotel").json()["revision"] == profile["revision"]
            old = post("profiles/hotel", {**command, "revision": command["revision"]-1})
            assert old.status == 409 and old.json()["error"] == "stale_draft"
            print("PASS: server refuses invalid publication, hidden section, structural loop, stale revision; dry check saves nothing")
            page.screenshot(path=out / "blocked.png", full_page=True)
            page.get_by_role("button", name="Ожидание → Обработаны · Нет права на переход. Изменить").first.click()
            expect(page.locator("article h2")).to_have_text("Права")
            expect(page.get_by_label("Права на переход Ожидание → Обработаны")).to_be_focused()
            page.get_by_label("Права на переход Ожидание → Обработаны").select_option("both")
            click("Сохранить и проверить маршруты")
            has("Другой маршрут")
            current = page.request.get(api_url+"profiles/hotel").json()
            unexplained = post("profiles/hotel", {"action": "publish", "revision": current["revision"]})
            assert unexplained.status == 409 and unexplained.json()["error"] == "reason_required", unexplained.text()
            click("К публикации")
            has("Изменённые переходы")
            assert page.get_by_role("button", name="Опубликовать").is_disabled()
            page.get_by_label("Обоснование изменений (обязательно)").fill("Завершение из работы — только администратор, сотрудник идёт через ожидание")
            click("Опубликовать")
            has("Действует v3")
            has("Пробное обращение")
            has("v3 · действует")
            second = context.new_page()
            second.goto(url)
            second.get_by_role("button", name="Прямой редактор", exact=True).click()
            second.get_by_label("Название этапа 3").fill("Ожидание гостя")
            second.get_by_role("button", name="Сохранить черновик", exact=True).click()
            expect(second.get_by_text("Черновик сохранён").first).to_be_visible(timeout=5000)
            second.close()
            click("Прямой редактор")
            page.get_by_label("Название этапа 2").fill("В работе у сотрудника")
            click("Сохранить черновик")
            has("Черновик изменён в другой вкладке")
            has("Переименованы")
            expect(page.get_by_label("Название этапа 2")).to_have_value("В работе у сотрудника")
            click("Оставить мои правки")
            click("Сохранить черновик")
            has("Черновик сохранён")
            click("Пошаговый мастер")
            exported = page.request.get(api_url + "part1/hotel/export").json()
            assert exported["source_version"] == 3 and "assistant" not in json.dumps(exported)
            exported_file = out / "exported-hotel.json"
            exported_file.write_text(json.dumps(exported, ensure_ascii=False), encoding="utf-8")
            page.screenshot(path=out / "editor.png")
            guest()
            page.get_by_label("Профиль").select_option("sport")
            guest()
            click("Выйти")
            login("employee")
            has("Свободный диалог")
            assert [m["slug"] for m in page.request.get(base + "/api/part1/memberships").json()["memberships"]] == ["nomad-lab"]
            assert page.get_by_label("Организация").count() == 0
            assert page.request.get(base + "/api/steppe-hostel/cases").status == 403
            assert page.locator("nav").get_by_text("Бизнес-процесс").count() == 0
            assert page.request.get(url.split("/part1/")[0]+"/api/nomad-lab/profiles/hotel").status == 403
            assert post("part1/hotel/compare", {}).status == 403
            page.get_by_label("Профиль").select_option("hotel")
            for version in ("v3", "v2"):
                expect(page.locator(".line").filter(has_text=version).first).to_be_visible()
            page.locator(".line").filter(has_text="v3").get_by_role("button", name="Взять диалог").click()
            has("Подача подтверждена")
            # Next-step shortcuts only focus the existing transition; they must
            # neither execute it nor masquerade as the actual transition button.
            shortcut = page.get_by_role("region", name="Следующий шаг").get_by_role("button", name="К переходу: В работе", exact=True)
            shortcut.click()
            expect(page.locator("#case-transition-work")).to_be_focused()
            expect(page.locator("article h2")).not_to_have_text("В работе")
            for dest in ("В работе", "Ожидание", "Обработаны"):
                click(dest)
                click("Подтвердить переход")
                expect(page.locator("article h2")).to_have_text(dest)
                if dest == "В работе":
                    assert page.get_by_role("button", name="Обработаны", exact=True).count() == 0
            page.get_by_placeholder("Ответ гостю").fill("Заявка обработана")
            click("Ответить")
            expect(page.get_by_placeholder("Ответ гостю")).to_have_value("")
            page.screenshot(path=out / "hotel.png", full_page=True)
            page.get_by_label("Профиль").select_option("sport")
            click("Взять диалог")
            has("Подача подтверждена")
            for dest in ("В работе", "Обработаны"):
                click(dest)
                click("Подтвердить переход")
                expect(page.locator("article h2")).to_have_text(dest)
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.screenshot(path=out / "sport.png", full_page=True)
            page.reload()
            page.get_by_label("Профиль").select_option("sport")
            has("Обработаны")
            click("Выйти")
            login("admin2")
            has("Действует v2")
            assert page.get_by_label("Организация").count() == 0
            for path in ("/api/nomad-lab/profiles/hotel", "/api/nomad-lab/cases", "/api/nomad-lab/part1/hotel/versions"):
                assert page.request.get(base + path).status == 403, path
            steppe = base + "/api/steppe-hostel/"
            target = page.request.get(steppe + "profiles/hotel").json()

            def preview(content):
                token = next(c["value"] for c in page.context.cookies() if c["name"] == "axon_part1_csrf")
                return page.request.post(steppe + "part1/hotel/import", headers={"X-CSRFToken": token},
                                         data={"revision": target["revision"], "file": content, "apply": False}).json()
            assert preview({**exported, "tenant_id": "x"})["error"].startswith("exchange")
            assert preview({**exported, "code": "sport"})["error"] == "exchange.code"
            orphan = deepcopy(exported)
            orphan["editable"]["pipeline"]["stages"].append({"id": "orphan", "title": "Сирота", "kind": "open"})
            assert preview(orphan)["error"] == "pipeline.unreachable"
            page.get_by_label("Файл профиля").set_input_files(str(exported_file))
            has("Проверка пройдена")
            click("Импортировать в черновик")
            has("Черновик заменён импортом")
            imported = page.request.get(steppe + "profiles/hotel").json()
            assert imported["config"]["pipeline"] == exported["editable"]["pipeline"], "draft must hold the imported workflow"
            click("Выйти")
            login("demo")
            has("Действует v3")
            history = page.request.get(api_url + "part1/hotel/versions").json()
            assert [v["number"] for v in history["versions"]] == [3, 2, 1], history
            assert history["versions"][0]["author"] == "demo" and history["versions"][0]["note"].startswith("Завершение из работы")
            terms_before = page.request.get(api_url + "profiles/hotel").json()["published_config"]["catalog"]
            has("История версий")
            page.get_by_role("button", name="Сравнить v2 с действующей").click()
            has("Изменённые переходы")
            page.get_by_role("button", name="Вернуть сценарий, поля и воронку v2").click()
            has("Текущие каталог, цены и остатки сохранятся")
            has("Сохранённый черновик будет заменён")
            page.get_by_label("Причина отката").fill("Возврат прямого завершения сотрудником")
            click("Вернуть v2")
            has("Действует v4")
            after = page.request.get(api_url + "profiles/hotel").json()
            v2 = next(v for v in history["versions"] if v["number"] == 2)["composition"]
            assert after["published"] == v2["pipeline"], "pipeline of v4 must equal v2"
            assert after["published_config"]["catalog"] == terms_before, "catalog must stay current"
            to_v1 = post("profiles/hotel", {"action": "rollback", "revision": after["revision"], "number": 1, "note": "без воронки"})
            assert to_v1.status == 409 and to_v1.json()["error"] == "required_route", to_v1.text()
            # This old cursor test intentionally creates 155 synthetic requests
            # in under a minute, exceeding the real per-peer opening budget.
            # Elevate ONLY that bucket while populating the disposable loopback
            # fixture; all permission checks, other guards and HTTP writes remain.
            # Dedicated HTTP security tests exercise the real 429 policy.
            from django.conf import settings
            from django.core.cache import caches
            from django.test import override_settings
            from axon import http_security
            assert settings.LOCAL and settings.AXON_FIXTURES and not settings.AXON_TRUST_PROXY_CLIENT_IP
            assert base.startswith("http://127.0.0.1:") and settings.AXON_HTTP_GUARDS
            limits = getattr(settings, "AXON_HTTP_GUARD_LIMITS", {})
            bucket = http_security._key("guest_open", ("127.0.0.1",))
            def open_synthetic_case():
                reply = post("chats", {"profile": "sport"})
                assert reply.status == 200, ("synthetic cursor fixture", reply.status)
                return reply.json()["case_id"]
            try:
                with override_settings(AXON_HTTP_GUARD_LIMITS={**limits, "guest_open": 500}):
                    created = [open_synthetic_case() for _ in range(150)]
                    seen, cursor = [], None
                    while True:
                        query = "part1/queue?profile=sport&closed=all&limit=50" + (f"&cursor={quote(cursor)}" if cursor else "")
                        body = page.request.get(api_url + query).json()
                        seen += [c["id"] for c in body["cases"]]
                        if cursor is None:
                            for _ in range(5):
                                open_synthetic_case()
                        cursor = body["next"]
                        if cursor is None:
                            break
            finally:
                # Discard only this disposable fixture's local bucket, not any
                # other rate-limit/cache state; override_settings restores policy.
                caches["http_guard"].delete(bucket)
            assert getattr(settings, "AXON_HTTP_GUARD_LIMITS", {}) == limits
            assert set(created) <= set(seen) and len(seen) == len(set(seen)), (len(created), len(seen))
            draft = page.request.get(api_url + "profiles/hotel").json()
            renamed = deepcopy(draft["config"])
            for stage in renamed["pipeline"]["stages"]:
                if stage["id"] == "done":
                    stage["title"] = "Завершены"
            saved = post("profiles/hotel", {"action": "save", "revision": draft["revision"], "config": renamed}).json()
            assert post("profiles/hotel", {"action": "publish", "revision": saved["revision"]}).status == 200
            hotel = page.request.get(api_url + "part1/queue?profile=hotel&closed=all&limit=100").json()["cases"]
            old_case = next(c for c in hotel if c["version"] == 3 and c["deal_stage"] == "done")
            assert old_case["stage_title"] == "Обработаны", old_case
            click("Заявки")
            page.get_by_label("Профиль").select_option("sport")
            has("Ассистент ведёт диалог")
            # Count only after the sport queue has finished loading: a late load would replace the appended page.
            page.wait_for_load_state("networkidle")
            expect(page.get_by_role("button", name="Показать ещё")).to_be_enabled()
            before_more = page.locator(".line").count()
            click("Показать ещё")
            expect(page.locator(".line")).not_to_have_count(before_more)
            page.get_by_label("Версия").select_option("2")
            click("Доска")
            for column in ("Новые", "В работе", "Ожидание", "Обработаны", "Отказ"):
                expect(page.get_by_role("region", name="Колонка " + column)).to_be_visible()
            hotel = page.request.get(api_url + "part1/queue?profile=hotel&closed=all&limit=100").json()["cases"]
            owned = next(c for c in hotel if c["mode"] == "human" and c["assignee"] and c["version"] == 3)
            chat = page.request.get(api_url + f"chats/{owned['chat_id']}?case_id={owned['id']}").json()
            assert chat["owner_unavailable"] is False, chat
            recover = {"action": "recover_owner", "expected_owner": chat["owner"], "expected_epoch": chat["owner_epoch"]}
            early = post(f"chats/{owned['chat_id']}", {**recover, "event_id": str(uuid4())})
            assert early.status == 409 and early.json()["error"] == "owner_available", early.text()
            owner_sql("UPDATE axon_membership SET enabled = false WHERE user_id = (SELECT id FROM auth_user WHERE username = 'employee')")
            page.get_by_label("Профиль").select_option("hotel")
            page.locator(".line").filter(has_text=owned["id"][:8]).get_by_role("button", name="Открыть").click()
            has("Владелец недоступен")
            click("Забрать диалог себе")
            has("Диалог теперь у вас")
            me = page.request.get(api_url + "part1/me").json()["member"]
            after = page.request.get(api_url + f"chats/{owned['chat_id']}?case_id={owned['id']}").json()
            assert after["owner"] == me and after["owner_unavailable"] is False, after
            stale = post(f"chats/{owned['chat_id']}", {**recover, "event_id": str(uuid4())})
            assert stale.status == 409 and stale.json()["error"] == "stale_owner", stale.text()
            deal = page.request.get(api_url + f"cases/{owned['id']}/deal").json()
            moved = post(f"cases/{owned['id']}/deal", {"to": "work", "expected_revision": deal["revision"],
                         "expected_case_revision": deal["case_revision"], "reason": "Повторная работа", "event_id": str(uuid4())})
            assert moved.status == 200, moved.text()
            page.locator(".transitions").get_by_role("button", name="В работе").click()
            page.get_by_label("Причина").fill("Возврат в работу")
            click("Подтвердить переход")
            has("Карточка обновлена")
            expect(page.locator("article h2")).to_have_text("В работе")
            assert all(int(c["cases_in_chat"]) >= 1 for c in page.request.get(api_url + "part1/queue?closed=all&limit=20").json()["cases"])
            # D04: customer card, where a contact came from, search and export without another tenant's data.
            shared_mark = "shared-d04@example.invalid"
            owner_sql("UPDATE axon_customer SET contacts = '{\"contact\": \"" + shared_mark + "\"}'::jsonb WHERE id = "
                      "(SELECT c.customer_id FROM axon_conversation c JOIN axon_case k ON k.conversation_id = c.id "
                      f"WHERE k.id = '{created[0]}')")
            own_chat = page.request.get(api_url + f"chats/{owned['chat_id']}?case_id={owned['id']}").json()
            assert own_chat["contact_source"] == "case" and own_chat["contacts"]["contact"] == "guest@example.invalid", own_chat
            click("Заявки")
            page.get_by_label("Профиль").select_option("hotel")
            page.locator(".line").filter(has_text=owned["id"][:8]).get_by_role("button", name="Открыть").click()
            has("Контакт из заявки")
            has("guest@example.invalid")
            click("Карточка клиента")
            card = page.get_by_role("region", name="Карточка клиента")
            expect(card.get_by_text("Контакт из заявки")).to_have_count(0)
            expect(card.get_by_text("Общий контакт клиента")).to_be_visible()
            expect(card.locator(".line").filter(has_text="№ " + str(owned["case_number"]))).to_be_visible()
            card.get_by_role("button", name="Открыть").first.click()
            expect(page.get_by_role("region", name="Карточка клиента")).to_have_count(0)
            expect(page.locator("article small").filter(has_text=owned["id"][:8]).first).to_be_visible()
            assert page.locator(".error").count() == 0
            found = page.request.get(api_url + "part1/queue?closed=all&q=shared-d04").json()["cases"]
            assert [c["id"] for c in found] == [created[0]], found
            assert page.request.get(api_url + "part1/queue?q=" + "x" * 101).status == 400
            assert page.request.get(api_url + "part1/queue?q=a%00b").status == 400
            page.get_by_label("Профиль").select_option("sport")
            page.get_by_label("Поиск по клиентам и контактам").fill("shared-d04")
            page.get_by_label("Поиск по клиентам и контактам").press("Enter")
            expect(page.get_by_role("region", name="Очередь").locator(".line")).to_have_count(1)
            page.locator(".line").filter(has_text=created[0][:8]).get_by_role("button", name="Открыть").click()
            has("Общий контакт клиента")
            has(shared_mark)
            shared_chat = page.request.get(api_url + f"chats/{page.request.get(api_url + 'part1/queue?closed=all&q=shared-d04').json()['cases'][0]['chat_id']}?case_id={created[0]}").json()
            assert shared_chat["contact_source"] == "customer", shared_chat
            customer_id = shared_chat["customer"]
            for code in ("hotel", "sport"):
                exported_now = page.request.get(api_url + f"part1/{code}/export")
                assert exported_now.status == 200 and shared_mark not in exported_now.text()
            click("Выйти")
            login("employee_b")
            expect(page.get_by_role("button", name="Выйти")).to_be_visible()
            expect(page.get_by_role("heading", name="Заявки", exact=True)).to_be_visible()
            assert page.request.get(api_url + "part1/queue?closed=all&q=shared-d04").json()["cases"] == []
            assert page.request.get(api_url + f"customers/{customer_id}").status == 404
            # Positive control: once the case is hers, the same search and card open, so the empty result above is the policy.
            owner_sql("UPDATE axon_case SET assignee_id = (SELECT m.id FROM axon_membership m JOIN auth_user u ON u.id = m.user_id "
                      "JOIN axon_organization o ON o.id = m.tenant_id WHERE u.username = 'employee_b' AND o.slug = 'nomad-lab') "
                      f"WHERE id = '{created[0]}'")
            assert [c["id"] for c in page.request.get(api_url + "part1/queue?closed=all&q=shared-d04").json()["cases"]] == [created[0]]
            mine_card = page.request.get(api_url + f"customers/{customer_id}").json()
            assert mine_card["contacts"] == {"contact": shared_mark}, mine_card
            click("Выйти")
            login("admin2")
            has("Действует v2")
            steppe = base + "/api/steppe-hostel/"
            assert page.request.get(base + f"/api/nomad-lab/customers/{customer_id}").status == 403
            other = page.request.get(steppe + f"customers/{customer_id}")
            assert other.status == 404 and shared_mark not in other.text(), other.text()
            assert page.request.get(steppe + "part1/queue?closed=all&q=shared-d04").json()["cases"] == []
            assert shared_mark not in page.request.get(steppe + "part1/hotel/export").text()
            # D05: channel settings and the review queue: route, new case, handoff that spends nothing.
            click("Выйти")
            login("demo")
            expect(page.get_by_role("button", name="Выйти")).to_be_visible()
            click("Каналы")
            page.get_by_label("Аккаунт").fill("1000001")
            # The stand runs AXON with LOCAL fixtures, where the allowed-accounts list (AXON_ACCOUNTS_<org>) is skipped.
            click("Подключить канал")
            has("/hooks/nomad-lab/")
            channel = page.request.get(api_url + "channels").json()["channels"][0]
            assert channel["enabled"] is False and channel["callback"].startswith("/hooks/nomad-lab/"), channel
            settings_panel = page.get_by_role("region", name="Канал instagram 1000001")
            settings_panel.get_by_label("Окно сборки сообщений, с").fill("7")
            expect(settings_panel.get_by_role("button", name="Сохранить настройки")).to_be_disabled()
            settings_panel.get_by_label("Окно сборки сообщений, с").fill("3")
            settings_panel.get_by_label("Включён").check()
            settings_panel.get_by_role("button", name="Сохранить настройки").click()
            has("не задан секрет подписи")
            hexid = channel["id"].replace("-", "").upper()
            os.environ[f"AXON_CHANNEL_{hexid}_SECRET"] = "synthetic-secret-0001"
            os.environ[f"AXON_CHANNEL_{hexid}_VERIFY"] = "synthetic-verify-0002"
            settings_panel.get_by_label("Сообщения на разбор администратору").check()
            settings_panel.get_by_role("button", name="Сохранить настройки").click()
            has("Настройки канала сохранены")
            channel = page.request.get(api_url + "channels").json()["channels"][0]
            assert (channel["enabled"], channel["collect_seconds"], channel["review_topics"]) == (True, 3, True), channel
            assert post(f"channels/{channel['id']}", {"enabled": True, "collect_seconds": 6}).status == 400
            groups = {}
            for letter in "ABC":
                web = post("chats", {"profile": "hotel"}).json()
                owner_sql(
                    "WITH t AS (INSERT INTO axon_channelthread (id, tenant_id, channel_id, sender, conversation_id) "
                    f"SELECT gen_random_uuid(), tenant_id, id, 'guest-{letter}', '{web['id']}' FROM axon_channel WHERE id = '{channel['id']}' "
                    "RETURNING id, tenant_id, channel_id) "
                    "INSERT INTO axon_channelinput (id, tenant_id, channel_id, arrival, plain_text, review_followup, external_id, sender, "
                    "body, kind, refs, public, state, thread_id, created_at, updated_at, occurred_at) "
                    f"SELECT gen_random_uuid(), tenant_id, channel_id, 0, true, false, 'mid-{letter}', 'guest-{letter}', 'Вход {letter}', "
                    "'message', '[]'::jsonb, false, 'review', id, now(), now(), now() FROM t")
                groups[letter] = web
            click("Обновить очередь")
            for letter in "ABC":
                has("Вход " + letter)
            review = page.get_by_role("region", name="Очередь разбора")
            item = lambda letter: review.locator(".line").filter(has_text="Вход " + letter)
            item("A").get_by_role("button", name="Направить в заявку № 1").click()
            page.get_by_label("Причина решения").fill("Продолжение той же поездки")
            click("Подтвердить решение")
            has("Сообщение направлено в заявку № 1")
            item("B").get_by_role("button", name="Открыть новую заявку").click()
            page.get_by_label("Причина решения").fill("Вторая поездка")
            click("Подтвердить решение")
            has("Открыта заявка № 2")
            chat_b = page.request.get(api_url + f"chats/{groups['B']['id']}").json()
            assert len(chat_b["cases"]) == 2, chat_b
            item("C").get_by_role("button", name="Передать сотруднику").click()
            page.get_by_label("Причина решения").fill("Нужен человек")
            click("Подтвердить решение")
            has("Диалог передан сотруднику")
            left = page.request.get(api_url + f"channels/{channel['id']}/review").json()["groups"]
            assert [g["input"]["body"] for g in left] == ["Вход C"] and left[0]["mode"] == "waiting", left
            expect(item("C").get_by_role("button", name="Передать сотруднику")).to_have_count(0)
            expect(item("C").get_by_text("Диалог уже ведёт сотрудник")).to_be_visible()
            stale = post(f"channels/{channel['id']}/inbox/{left[0]['input']['id']}/route",
                         {"event_id": str(uuid4()), "expected_seq": left[0]["expected_seq"] + 1, "case_id": groups["C"]["case_id"], "reason": "x"})
            assert stale.status == 409 and stale.json()["error"] == "stale_history", stale.text()
            numbers = dict(owner_sql("SELECT i.external_id, k.number FROM axon_channelinput i JOIN axon_case k ON k.id = i.case_id "
                                     "WHERE i.external_id IN ('mid-A', 'mid-B')"))
            assert numbers == {"mid-A": 1, "mid-B": 2}, numbers

            def seed_after_b(external, body, state):
                owner_sql("INSERT INTO axon_channelinput (id, tenant_id, channel_id, arrival, plain_text, review_followup, external_id, "
                          "sender, body, kind, refs, public, state, thread_id, created_at, updated_at, occurred_at) "
                          f"SELECT gen_random_uuid(), tenant_id, channel_id, 0, true, false, '{external}', sender, '{body}', 'message', "
                          f"'[]'::jsonb, false, '{state}', thread_id, now(), now(), now() FROM axon_channelinput WHERE external_id = 'mid-B'")
            # Two cases, a history and a follow-up from the same guest: the decision must carry the queue digest.
            seed_after_b("mid-B2", "Вход B2", "review")
            seed_after_b("mid-B3", "Вход B3", "queued")
            click("Обновить очередь")
            expect(item("B2").get_by_text("Следом от гостя: «Вход B3»")).to_be_visible()
            item("B2").get_by_role("button", name="Направить в заявку № 2").click()
            page.get_by_label("Причина решения").fill("Уточнение ко второй поездке")
            seed_after_b("mid-B4", "Вход B4", "queued")
            click("Подтвердить решение")
            has("Очередь обновлена")
            expect(page.get_by_label("Причина решения")).to_have_count(0)
            item("B2").get_by_role("button", name="Направить в заявку № 2").click()
            page.get_by_label("Причина решения").fill("Уточнение ко второй поездке")
            click("Подтвердить решение")
            has("Сообщение направлено в заявку № 2")
            routed = owner_sql("SELECT k.number FROM axon_channelinput i JOIN axon_case k ON k.id = i.case_id WHERE i.external_id = 'mid-B2'")
            assert routed == [(2,)], routed
            click("Выйти")
            login("employee_b")
            expect(page.get_by_role("button", name="Выйти")).to_be_visible()
            assert page.locator("nav").get_by_text("Каналы").count() == 0
            assert page.request.get(api_url + "channels").status == 403
            assert page.request.get(api_url + f"channels/{channel['id']}/review").status == 403
            click("Выйти")
            login("admin2")
            has("Действует v2")
            assert page.request.get(api_url + "channels").status == 403
            assert page.request.get(steppe + f"channels/{channel['id']}/review").status == 404
            # C01 v2, C02-C04 card and takeover, D06 deliveries: see verify_flows.
            run_all(Stand(page=page, context=context, url=url, api_url=api_url, base=base, post=post, click=click, has=has,
                          login=login, owner_sql=owner_sql, channel_id=channel["id"]))
            # E03, E05, E06 and the login field: see verify_p2.
            run_p2(Stand(page=page, context=context, url=url, api_url=api_url, base=base, post=post, click=click, has=has,
                         login=login, owner_sql=owner_sql, channel_id=channel["id"]))
            # E01, E04, accessibility (5.3) and review fixes: see verify_p3.
            run_p3(Stand(page=page, context=context, url=url, api_url=api_url, base=base, post=post, click=click, has=has,
                         login=login, owner_sql=owner_sql, channel_id=channel["id"]))
            # AXON 0.77 in part 1: see verify_p4.
            run_p4(Stand(page=page, context=context, url=url, api_url=api_url, base=base, post=post, click=click, has=has,
                         login=login, owner_sql=owner_sql, channel_id=channel["id"]))
            # Channels package A: Telegram polling, greeting, channel loop, «Диалоги» API, takeover, request: see verify_p5.
            run_p5(Stand(page=page, context=context, url=url, api_url=api_url, base=base, post=post, click=click, has=has,
                         login=login, owner_sql=owner_sql, channel_id=channel["id"]))
            # Channels package C: the website visitor's web chat and two leftovers: see verify_p6.
            run_p6(Stand(page=page, context=context, url=url, api_url=api_url, base=base, post=post, click=click, has=has,
                         login=login, owner_sql=owner_sql, channel_id=channel["id"]))
            assert not errors, errors
            print("PASS: Django, CSRF, PostgreSQL, guest categories from profile + no-offer, two tenants + membership switch + cross-tenant 403, admin/employee, catalog price gate, used category value, own field, wizard gating, delete consequences + Escape, direct editor issue, detour, lost, scenario set confirm + stale, rule focus, reason required, publish, two tabs keep my edits, pinned v2/v3, hotel + sport, reply, reload, history + rollback v2 -> v4 on current terms, queue cursor over 155 cases, version labels, board, owner recovery with epoch, stale decision refreshes the card, profile export/import with tamper, wrong code and dead-end refusals, customer card with case/shared contact, server search, no contact in export, search/URL closed to another employee and tenant, channel connect with secrets check, collect window 0-5, review queue route / new case / handoff without spending the input, two-case routing with a queued follow-up and a queue change refused then retried, stale history, channels closed to employee and other tenant")
        except Exception:
            print("FAILED PAGE", page.locator("body").inner_text()[-1000:], errors)
            page.screenshot(path=out / "diagnostic.png", full_page=True)
            raise
        finally:
            browser.close()


def verify_experiment(url, pin):
    """Experiment mode: fixed interface, reference solution scored by the hidden checks."""
    from experiment import reference
    exe = next((Path(os.environ["LOCALAPPDATA"]) / "ms-playwright").glob(
        "chromium_headless_shell-*/*/chrome-headless-shell.exe"))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(exe))
        page = browser.new_context(viewport={"width": 1366, "height": 850}, locale="ru-RU").new_page()
        page.set_default_timeout(4500)
        page.goto(url)
        page.locator("input[name=username]").fill("demo")
        page.locator("input[type=password]").fill(pin)
        page.get_by_role("button", name="Войти", exact=True).click()
        expect(page.locator("#direct-catalog")).to_be_visible(timeout=5000)
        assert page.get_by_role("button", name="Пошаговый мастер").count() == 0
        assert page.locator("nav").get_by_text("Путь гостя").count() == 0
        api = url.split("/part1/")[0] + "/api/nomad-lab/"

        def post(path, body):
            token = next(c["value"] for c in page.context.cookies() if c["name"] == "axon_part1_csrf")
            response = page.request.post(api + path, data=body, headers={"X-CSRFToken": token})
            assert response.status == 200, (path, response.text())
            return response.json()

        profile = page.request.get(api + "profiles/hotel").json()
        bad = deepcopy(profile["config"])
        bad["catalog"]["rate-a"]["nightly"] = "0.00"
        assert post("profiles/hotel", {"action": "check", "revision": profile["revision"], "config": bad})["ok"] is False
        saved = post("profiles/hotel", {"action": "save", "revision": profile["revision"], "config": reference("A", profile["config"])})
        scenarios = page.request.get(api + "part1/hotel/scenarios").json()
        # The stand confirms the default set, so the participant never meets that step.
        assert scenarios["confirmed"] is True and scenarios["version"] == 1, scenarios
        post("profiles/hotel", {"action": "publish", "revision": saved["revision"], "note": "Эталонное решение задания A"})
        browser.close()
