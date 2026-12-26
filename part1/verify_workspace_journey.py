"""Stage 7 staff workspace journey on the disposable local stand.
Only synthetic profiles/accounts, disabled channel records and dry-run team checks are used.
No external channel, visitor, model, PMS or registry mutation outside this test database.
"""
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import expect

def run(s):
    p=s.page;p.set_default_timeout(12000)
    assert urlsplit(s.base).hostname in {"127.0.0.1","localhost","::1"}
    out=Path(__file__).resolve().parent/"checks";out.mkdir(exist_ok=True)
    nav=lambda:p.get_by_role("navigation",name="Основные разделы")
    def open_section(name):
        nav().get_by_role("button",name=name,exact=True).click()
        expect(p.get_by_role("heading",name=name,exact=True).first).to_be_visible()
    def hub():
        p.get_by_role("button",name="Рабочий центр",exact=True).click()
        d=p.get_by_role("dialog",name="Рабочий центр",exact=True)
        expect(d).to_be_visible()
        return d
    def close_hub(d):
        p.keyboard.press("Escape");expect(d).to_have_count(0)
        expect(p.get_by_role("button",name="Рабочий центр",exact=True)).to_be_focused()

    # Existing default still launches the published hotel process.
    expect(p.get_by_text("Действует v2",exact=False).first).to_be_visible()
    writes=[]
    p.on("request",lambda r:writes.append(r.url) if r.method=="POST" else None)
    d=hub()
    expect(d.get_by_text("Все доступные профили этой организации.",exact=False)).to_be_visible()
    expect(d.get_by_text("Назначено мне",exact=True)).to_be_visible()
    expect(d.get_by_text("Записей каналов",exact=True)).to_be_visible()
    expect(d.get_by_text("Они не подтверждают активную связь",exact=False)).to_be_visible()
    expect(d.get_by_text("Nomad Lab",exact=True)).to_be_visible()
    expect(d.get_by_text("Администратор",exact=True)).to_be_visible()
    assert not writes,"Opening the workspace hub should read only"
    d.screenshot(path=out/"axon-stage7-workspace-admin.png",animations="disabled")
    close_hub(d)

    # Existing quick jump accepts mixed-language task aliases and real keyboard navigation.
    p.get_by_role("button",name="Найти раздел",exact=True).click()
    jump=p.get_by_role("dialog",name="Быстрый переход")
    search=jump.get_by_role("searchbox")
    search.fill("workflow");expect(jump.locator(".ax-jump-list button")).to_have_count(1)
    search.press("ArrowDown");expect(jump.locator(".ax-jump-list button").first).to_be_focused()
    p.keyboard.press("Enter");expect(jump).to_have_count(0)
    expect(p.get_by_text("Действует v2",exact=False).first).to_be_visible()

    # Configure records only; neither secret nor token is present, neither record enabled.
    open_section("Каналы")
    channels=p.locator(".ax-screen")
    expect(channels.get_by_role("heading",name="Конфигурация каналов")).to_be_visible()
    def create(provider,account):
        channels.get_by_label("Провайдер",exact=True).select_option(provider)
        channels.get_by_label("Аккаунт",exact=True).fill(account)
        with p.expect_response(lambda r:r.url.endswith("/channels") and r.request.method=="POST") as saved:
            channels.get_by_role("button",name="Подключить канал",exact=True).click()
        assert saved.value.ok,saved.value.text()
        raw=p.request.get(s.base+"/api/nomad-lab/channels").json()["channels"]
        c=next(x for x in raw if x["account"]==account)
        assert not c["enabled"] and not c["verification_configured"] and not c["token_configured"],c
        return c
    hotel=create("instagram","7021701")
    p.get_by_label("Профиль",exact=True).select_option("sport")
    expect(p.get_by_label("Профиль",exact=True)).to_have_value("sport")
    sport=create("telegram","7021702")
    assert hotel["profile"]=="hotel" and sport["profile"]=="sport"
    channels.get_by_label("Показывать каналы").select_option("current")
    expect(channels.get_by_role("region",name="Канал telegram 7021702")).to_be_visible()
    expect(channels.get_by_role("region",name="Канал instagram 7021701")).to_have_count(0)
    expect(channels.get_by_label("Показывать каналы")).to_have_value("current")
    channels.get_by_label("Показывать каналы").select_option("all")
    expect(channels.get_by_role("region",name="Канал instagram 7021701")).to_be_visible()
    expect(channels.get_by_role("region",name="Канал telegram 7021702")).to_be_visible()

    # A failed read cannot masquerade as an empty config, or leave obsolete editable controls.
    config_url=s.base+"/api/nomad-lab/channels"
    def fail_config(route):
        if route.request.method=="GET":route.fulfill(status=503,json={"error":"test_read_failed"})
        else:route.continue_()
    p.route(config_url,fail_config)
    try:
        channels.get_by_role("button",name="Обновить",exact=True).click()
        expect(channels.get_by_text("Конфигурацию не удалось получить.",exact=False)).to_be_visible()
        expect(channels.get_by_role("button",name="Подключить канал",exact=True)).to_be_disabled()
        expect(channels.get_by_text("Каналов пока нет.",exact=False)).to_have_count(0)
        expect(channels.get_by_role("region",name="Канал instagram 7021701")).to_have_count(0)
    finally:p.unroute(config_url,fail_config)
    channels.get_by_role("button",name="Обновить",exact=True).click()
    expect(channels.get_by_role("region",name="Канал instagram 7021701")).to_be_visible()
    expect(channels.get_by_role("button",name="Подключить канал",exact=True)).to_be_enabled()
    for w in (320,390,768,1366):
        p.set_viewport_size({"width":w,"height":900})
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),("channels overflow",w)
    p.set_viewport_size({"width":1366,"height":900})
    channels.locator(".ax-channel-overview").screenshot(path=out/"axon-stage7-channel-config.png",animations="disabled")

    # Team operations are preflight only, including an unused invite command.
    open_section("Команда")
    team=p.locator(".ax-team-page")
    before=p.request.get(s.base+"/api/nomad-lab/part1/members").json()
    team.get_by_label("Поиск участника").fill("employee_b")
    expect(team.get_by_role("button",name="Отключить: demo")).to_have_count(0)
    disabled=team.get_by_role("button",name="Отключить: employee_b")
    disabled.click()
    preflight=team.get_by_role("status",name="Результат проверки изменения")
    expect(preflight).to_contain_text("Доступ ещё не изменён")
    expect(preflight).to_contain_text("python team_admin.py --org nomad-lab disable employee_b")
    expect(preflight.get_by_role("button",name="Копировать команду")).to_be_enabled()
    assert p.request.get(s.base+"/api/nomad-lab/part1/members").json()==before
    p.keyboard.press("Escape");expect(preflight).to_have_count(0);expect(disabled).to_be_focused()
    form=team.get_by_role("form",name="Пригласить участника")
    form.get_by_label("Учётная запись",exact=True).fill("new_staff_demo")
    expect(form.locator("code")).to_have_text("python team_admin.py --org nomad-lab invite new_staff_demo employee")
    expect(form.get_by_text("TEAM_PASSWORD",exact=False)).to_be_visible()
    assert p.request.get(s.base+"/api/nomad-lab/part1/members").json()==before
    team.get_by_label("Поиск участника").fill("")
    for w in (320,390,768,1366):
        p.set_viewport_size({"width":w,"height":900})
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),("team overflow",w)
    team.screenshot(path=out/"axon-stage7-team.png",animations="disabled")

    # Confirm switch is transactional. A retired screen must not show in the loading state.
    candidate=s.base+"/api/steppe-hostel/part1/me";delayed=[]
    p.route(candidate,lambda route:delayed.append(route))
    try:
        p.get_by_label("Организация",exact=True).select_option("steppe-hostel")
        expect(p.get_by_text("Переключаем организацию…",exact=True)).to_be_visible()
        expect(p.locator(".ax-screen")).to_have_count(0)
        expect(p.locator(".ax-login-form")).to_have_count(0)
        for _ in range(20):
            if delayed:break
            p.wait_for_timeout(50)
        assert delayed
        delayed.pop().fulfill(status=503,json={"error":"candidate_unavailable"})
        expect(p.get_by_text("Вы остались в прежнем рабочем пространстве.",exact=False)).to_be_visible()
        expect(p.get_by_label("Организация",exact=True)).to_have_value("nomad-lab")
        expect(p.get_by_role("heading",name="Команда",exact=True)).to_be_visible()
        expect(p.locator(".ax-login-form")).to_have_count(0)
    finally:
        for route in delayed:route.abort()
        p.unroute(candidate)
    p.get_by_label("Организация",exact=True).select_option("steppe-hostel")
    expect(p.get_by_role("heading",name="Заявки",exact=True)).to_be_visible()
    expect(nav().get_by_role("button",name="Каналы",exact=True)).to_have_count(0)
    expect(nav().get_by_role("button",name="Команда",exact=True)).to_have_count(0)
    d=hub()
    expect(d.get_by_text("Steppe Hostel",exact=True)).to_be_visible()
    expect(d.get_by_text("Сотрудник",exact=True)).to_be_visible()
    expect(d.get_by_role("heading",name="Конфигурация каналов")).to_have_count(0)
    expect(d.get_by_role("button",name="Команда",exact=True)).to_have_count(0)
    close_hub(d)

    # Current member locale and profile persist through the hub; no hotel-only links in sport.
    p.get_by_label("Организация",exact=True).select_option("nomad-lab")
    expect(p.get_by_text("Действует v2",exact=False).first).to_be_visible()
    p.get_by_label("Профиль",exact=True).select_option("sport")
    expect(nav().get_by_role("button",name="Номерной фонд",exact=True)).to_have_count(0)
    for l,label,heading in (("ky","Интерфейстин тили","Иш борбору"),("en","Interface language","Workspace hub")):
        p.locator(".ax-topbar .ax-locale select").select_option(l)
        p.get_by_role("button",name=heading,exact=True).click()
        d=p.get_by_role("dialog",name=heading)
        expect(d.get_by_role("heading",name=heading)).to_be_visible()
        p.set_viewport_size({"width":320,"height":844})
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),("hub overflow",l)
        p.keyboard.press("Escape");expect(d).to_have_count(0)
        expect(p.locator(".ax-topbar .ax-context select").last).to_have_value("sport")
    p.locator(".ax-topbar .ax-locale select").select_option("ru")
    p.set_viewport_size({"width":390,"height":844})
    d=hub();d.screenshot(path=out/"axon-stage7-workspace-mobile.png",animations="disabled");close_hub(d)

    # Login role preset only fills the username. No password or sign-in is submitted by the shortcut.
    p.get_by_role("button",name="Выйти",exact=True).click()
    p.get_by_text("Как войти в учебный стенд",exact=True).click()
    before_count=len(writes)
    p.locator(".ax-demo-choices button").filter(has_text="employee").first.click()
    expect(p.locator("input[name=username]")).to_have_value("employee")
    expect(p.locator("input[name=password]")).to_have_value("")
    assert len(writes)==before_count
    d=p.locator(".ax-login-form");d.screenshot(path=out/"axon-stage7-login-demo.png",animations="disabled")
    s.login("employee")
    expect(p.get_by_role("heading",name="Заявки",exact=True)).to_be_visible()
    # Revoke only this disposable synthetic membership; restore it even if assertion fails.
    sql="UPDATE axon_membership SET enabled = %s WHERE user_id = (SELECT id FROM auth_user WHERE username='employee') AND tenant_id = (SELECT id FROM axon_organization WHERE slug='nomad-lab')"
    s.owner_sql(sql % "false")
    try:
        nav().get_by_role("button",name="Сводка",exact=True).click()
        expect(p.locator(".ax-login-form")).to_be_visible()
        expect(p.get_by_text("Доступ к рабочему пространству больше не подтверждён.",exact=False)).to_be_visible()
        expect(p.locator(".ax-screen")).to_have_count(0)
    finally:s.owner_sql(sql % "true")
    p.get_by_role("button",name="Проверить текущий вход",exact=True).click()
    expect(p.get_by_role("heading",name="Заявки",exact=True)).to_be_visible()
    assert nav().get_by_role("button",name="Команда",exact=True).count()==0
    print("PASS: role-scoped hub, keyboard quick search, profile-aware disabled channel records, explicit failed read states, no team writes, transactional organisation switch, sport scope, RU/KY/EN, 320–1366 width, login preset and revoked access retirement.",flush=True)

