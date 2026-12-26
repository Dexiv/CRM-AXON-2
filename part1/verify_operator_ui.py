"""User-entry Chromium check for the operator workbench. Only synthetic local guest data."""
from datetime import datetime,timedelta
import secrets,re
from uuid import uuid4
from playwright.sync_api import expect
from verify_flows import relogin,SHOTS
LIVE=25000


def run(s):
    page=s.page
    guest=page.context.browser.new_context()
    try:
        req=guest.request
        csrf=req.get(s.base+"/api/csrf").json()["csrf"]
        headers={"X-CSRFToken":csrf}
        def open_guest(profile):
            r=req.post(s.api_url+"chats",data={"profile":profile,"opening_key":secrets.token_hex(32)},headers=headers)
            assert r.ok,r.status
            return r.json()
        def turn(chat,action,**kwargs):
            r=req.post(s.api_url+"chats/"+chat["id"],data={"action":action,"case_id":chat["case_id"],"event_id":str(uuid4()),**kwargs},
              headers={**headers,"X-Chat-Token":chat["token"]})
            assert r.ok,(action,r.status,r.text()[:300])
            return r.json()
        sport=open_guest("sport")
        assert turn(sport,"handoff")["mode"]=="waiting"
        page.get_by_label("Профиль").select_option("hotel")
        s.click("Диалоги")
        expect(page.get_by_role("link",name=re.compile("Открыть веб-чат сайта"))).to_have_attribute("href",re.compile("profile=hotel$"))
        selector='[data-chat="'+sport["id"]+'"]'
        item=page.locator(selector)
        expect(item).to_be_visible(timeout=LIVE)
        item.click()
        expect(page.get_by_role("button",name="Открыть карточку заявки №1")).to_be_visible(timeout=LIVE)
        page.get_by_role("button",name="Открыть карточку заявки №1").click()
        expect(page.get_by_label("Профиль")).to_have_value("sport",timeout=LIVE)
        card=page.get_by_role("region",name="Следующий шаг")
        expect(card).to_contain_text("Взять диалог",timeout=LIVE)
        expect(card).to_contain_text("запись сотрудника не заменяет согласие гостя")
        page.get_by_role("article",name="Карточка заявки").get_by_role("button",name="Взять диалог").click()
        expect(card).to_contain_text("Уточнить данные в диалоге",timeout=LIVE)
        card.get_by_role("button",name="К диалогу").click()
        expect(page.get_by_label("Профиль")).to_have_value("sport")
        expect(page.locator(selector)).to_have_attribute("aria-current","true",timeout=LIVE)
        expect(page.get_by_role("link",name=re.compile("Открыть веб-чат сайта"))).to_have_attribute("href",re.compile("profile=sport$"))
        expect(page.get_by_role("form",name="Ответ гостю")).to_be_visible()
        page.get_by_role("button",name="Открыть карточку заявки №1").click()
        expect(card).to_be_visible(timeout=LIVE)
        page.get_by_label("Язык интерфейса").select_option("en")
        expect(page.get_by_role("region",name="Next step")).to_contain_text("Clarify details in conversation")
        page.get_by_label("Interface language").select_option("ky")
        expect(page.get_by_role("region",name="Кийинки кадам")).to_contain_text("Диалогдо маалыматтарды тактоо")
        page.get_by_label("Интерфейстин тили").select_option("ru")
        page.set_viewport_size({"width":390,"height":844})
        expect(card).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+2")
        page.screenshot(path=SHOTS/"operator-mobile.png",full_page=True)
        page.set_viewport_size({"width":1440,"height":900})

        hotel=open_guest("hotel")
        assert turn(hotel,"handoff")["mode"]=="waiting"
        relogin(s,"employee")
        s.click("Заявки")
        page.get_by_label("Профиль").select_option("hotel")
        page.get_by_role("button",name="Без ответственного").click()
        line=page.get_by_role("region",name="Очередь").locator(".ops-case").filter(has_text=hotel["case_id"][:8])
        expect(line).to_be_visible(timeout=LIVE)
        expect(line).to_contain_text("Взять диалог")
        line.get_by_role("button",name="Взять диалог").click()
        expect(card).to_contain_text("Уточнить данные в диалоге",timeout=LIVE)
        due=page.get_by_role("region",name="Срок и заметки команды")
        expect(due).to_be_visible()
        # Existing deadline setter is a case-scoped service record, never a message.
        due.locator("input[type=datetime-local]").fill((datetime.now()-timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"))
        due.locator("form").first.get_by_role("button").first.click()
        expect(card).to_contain_text(re.compile("Просрочен",re.I),timeout=LIVE)
        page.get_by_role("button",name="С истёкшим сроком").click()
        expect(line).to_be_visible(timeout=LIVE)
        relogin(s,"demo")
        print("PASS: exact sport to case profile switch and reverse deep link, role-safe claim, operator action/due filter, RU/KY/EN and 390px mobile")
    finally:
        guest.close()
