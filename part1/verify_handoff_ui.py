"""Browser QA of the real handoff panel and explicit staff draft from an existing web case."""
from datetime import date,timedelta
import re,secrets
from uuid import uuid4
from playwright.sync_api import expect
from verify_flows import relogin,SHOTS

LIVE=20000

def run(s):
    page=s.page
    # Separate guest session from the staff browser; no real channel or model.
    guest=page.context.browser.new_context()
    try:
        api=guest.request
        csrf=api.get(s.base+"/api/csrf").json()["csrf"]
        headers={"X-CSRFToken":csrf}
        opened=api.post(s.api_url+"chats",data={"profile":"hotel","opening_key":secrets.token_hex(32)},headers=headers)
        assert opened.ok,opened.status
        chat=opened.json();case=chat["case_id"]
        def command(data):
            response=api.post(s.api_url+"chats/"+chat["id"],data={**data,"case_id":case,"event_id":str(uuid4())},
                               headers={**headers,"X-Chat-Token":chat["token"]})
            assert response.ok,(response.status,response.text()[:300])
            return response.json()
        day=date.today()+timedelta(days=1);end=day+timedelta(days=2)
        facts={"check_in":day.isoformat(),"check_out":end.isoformat(),"rooms":1,"adults":4,"children_ages":"none","category":"Double"}
        assert not command({"action":"quote","fields":facts}).get("offer")
        answer=command({"action":"message","text":"На те же даты без пакета?"})
        assert answer["availability"]["details"]["availability_reason"]=="capacity"
        assert command({"action":"handoff"})["mode"]=="waiting"

        relogin(s,"employee")
        s.click("Диалоги")
        item=page.get_by_role("region",name="Список диалогов").get_by_role("button",name=re.compile("Веб-гость")).first
        expect(item).to_be_visible(timeout=LIVE)
        item.click()
        expect(page.get_by_role("region",name="Контекст для сотрудника")).to_have_count(0)
        page.get_by_role("button",name="Взять диалог").click()
        panel=page.get_by_role("region",name="Контекст для сотрудника")
        expect(panel).to_be_visible(timeout=LIVE)
        expect(panel).to_contain_text("Предпочтение: без пакета")
        expect(panel).to_contain_text("Вместимость не подходит")
        expect(panel).to_contain_text("Учебный реестр")
        expect(panel).to_contain_text(day.isoformat())
        expect(panel).to_contain_text(end.isoformat())
        panel.get_by_role("button",name="Копировать сводку").click()
        # Clipboard may require OS permission. A manual copy field is an honest fallback.
        expect(panel.locator("[role=status], textarea").first).to_be_visible()
        panel.get_by_role("button",name="Использовать условия в черновике").click()
        form=page.get_by_role("form",name="Оформление заявки №1")
        expect(form).to_be_visible(timeout=LIVE)
        expect(form.locator("input[type=date]").first).to_have_value(day.isoformat())
        expect(form.locator("input[type=date]").nth(1)).to_have_value(end.isoformat())
        expect(form).to_contain_text("не согласие гостя")
        assert not s.page.request.get(s.api_url+f"part1/intake/{case}").json()["staff"]
        form.get_by_role("button",name="Оформить заявку №1").click()
        expect(page.get_by_text("Оформлена:",exact=False).first).to_contain_text("Веб-чат",timeout=LIVE)
        record=s.page.request.get(s.api_url+f"part1/intake/{case}").json()
        assert record["staff"] and record["source_title"]=="Веб-чат"
        page.get_by_label("Язык интерфейса").select_option("en")
        e=page.get_by_role("region",name="Staff handoff context")
        expect(e).to_contain_text("Preference: room only")
        expect(e).to_contain_text("Capacity mismatch")
        page.get_by_label("Interface language").select_option("ky")
        expect(page.get_by_role("region",name="Кызматкер үчүн маалымат")).to_contain_text("Каалоо: пакетсиз")
        page.get_by_label("Интерфейстин тили").select_option("ru")
        page.get_by_role("button",name="Открыть карточку заявки №1").click()
        card=page.get_by_role("region",name="Контекст для сотрудника")
        expect(card).to_be_visible(timeout=LIVE)
        card.get_by_role("button",name="К переписке и истории").click()
        assert page.locator("#case-log-actions").evaluate("(el)=>el.open")
        assert page.locator("#case-log-dialogue").evaluate("(el)=>el.open")
        page.set_viewport_size({"width":390,"height":844})
        expect(card).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+2")
        page.screenshot(path=SHOTS/"handoff-mobile.png",full_page=True)
        page.set_viewport_size({"width":1440,"height":900})
        relogin(s,"demo")
        print("PASS: handoff browser role gate, copy/use draft explicit, web intake not guest consent, localization, card history, mobile layout")
    finally:
        guest.close()
