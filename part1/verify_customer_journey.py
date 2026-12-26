'''Customer directory -> exact historical request, contact edit conflict and role scope.
Fresh disposable PostgreSQL only; no external client or model.
'''
from pathlib import Path
from uuid import uuid4
from playwright.sync_api import expect
from verify_flows import relogin
from verify_p3 import intake, ok

def run(s):
    page=s.page
    page.set_default_timeout(15000)
    label="Учебный клиент — связанный маршрут"
    first=ok(intake(s,{"customer":{"name":label,"contact":"synthetic-journey@example.invalid"},"facts":{"adults":2}}))
    second=ok(intake(s,{"customer":{"id":first["customer"]},"allow_duplicate":True,
                         "profile":"sport","facts":{"participants":2}}))
    customer=first["customer"]
    assert first["case_id"]!=second["case_id"]

    def directory(value):
        s.click("Клиенты")
        region=page.get_by_role("region",name="Справочник клиентов")
        region.get_by_label("Поиск клиента").fill(value)
        region.get_by_role("button",name="Найти",exact=True).click()
        return region
    region=directory(label)
    history=region.get_by_role("button",name="История клиента "+label,exact=True)
    expect(history).to_be_visible();history.click()
    card=region.get_by_role("region",name="Карточка клиента")
    expect(card).to_contain_text("synthetic-journey@example.invalid")
    row=card.locator(".line").filter(has_text="sport ·")
    expect(row).to_have_count(1)
    expect(card.locator(".line").filter(has_text="hotel ·")).to_have_count(1)
    # Profile and exact case ID must travel together. No opening sport in hotel queue.
    row.get_by_role("button",name="Открыть",exact=True).click()
    expect(page.get_by_label("Профиль",exact=True)).to_have_value("sport")
    expect(page.get_by_role("region",name="Создано сотрудником")).to_be_visible()
    assert page.request.get(s.api_url+"part1/intake/"+second["case_id"]).json()["staff"]
    region=directory(label)
    current=page.request.get(s.api_url+"part1/customers/"+customer).json()
    region.get_by_role("button",name="Изменить клиента "+label,exact=True).click()
    editor=region.locator("form.confirm")
    expect(editor.get_by_label("Имя клиента")).to_be_focused()
    editor.get_by_label("Имя клиента").fill(label+" / мой черновик")
    # Concurrent write by the same authenticated operator, representing another tab.
    changed=ok(s.post("part1/customers/"+customer,{"name":label+" / новая запись","contact":current["contact"],"expected":current["version"]}))
    with page.expect_response(lambda r:r.url.endswith("/part1/customers/"+customer) and r.request.method=="POST") as stale:
        editor.get_by_role("button",name="Сохранить",exact=True).click()
    assert stale.value.status==409
    expect(editor.get_by_role("alert")).to_contain_text("Ваш черновик сохранён")
    expect(editor.get_by_label("Имя клиента")).to_have_value(label+" / мой черновик")
    expect(editor.get_by_role("button",name="Сохранить",exact=True)).to_be_disabled()
    assert page.request.get(s.api_url+"part1/customers/"+customer).json()["name"]==changed["name"]
    editor.get_by_role("button",name="Оставить мой черновик",exact=True).click()
    editor.get_by_role("button",name="Сохранить",exact=True).click()
    expect(region).to_contain_text(label+" / мой черновик")

    # Employee history on a customer with both own and another employee's request
    # must neither disclose shared contact nor show the other case.
    relogin(s,"employee")
    limited_label="Учебный клиент только часть обращений"
    own=ok(intake(s,{"customer":{"name":limited_label,"contact":"synthetic-restricted@example.invalid"}}))
    relogin(s,"demo")
    other=ok(intake(s,{"customer":{"id":own["customer"]},"allow_duplicate":True,"profile":"sport"}))
    relogin(s,"employee")
    region=directory(limited_label)
    region.get_by_role("button",name="История клиента "+limited_label,exact=True).click()
    card=region.get_by_role("region",name="Карточка клиента")
    expect(card).to_contain_text("Общий контакт скрыт или не указан.")
    expect(card.get_by_role("button",name="Открыть",exact=True)).to_have_count(1)
    raw=page.request.get(s.api_url+"customers/"+own["customer"]).json()
    assert [c["case_id"] for c in raw["cases"]]==[own["case_id"]]
    assert other["case_id"] not in str(raw) and not raw["contacts"]
    assert page.request.get(s.api_url+"customers/"+customer).status==404
    expect(region.get_by_role("button",name="Изменить клиента "+limited_label)).to_have_count(0)

    # Stable container selectors through locale switch: accessible labels are localized.
    region=page.locator(".customer-directory")
    card=region.locator(".customer-history")
    for language, title in [("en","Request history"),("ky","Өтүнүчтөрдүн тарыхы"),("ru","История обращений")]:
        page.locator(".ax-locale select").first.select_option(language)
        expect(region.get_by_text(title,exact=True)).to_be_visible()
        expect(card.get_by_text(limited_label,exact=False).first).to_be_visible()
    page.set_viewport_size({"width":390,"height":844})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    card.screenshot(path=str(Path(__file__).resolve().parent/"checks"/"stage7-customer-history.png"))
    relogin(s,"demo")
    print("PASS customer directory same authorized history, sport-profile exact case link, stale edit preserved and explicit retry, role-hidden contact and sibling excluded, RU/KY/EN and mobile; no external calls.",flush=True)
