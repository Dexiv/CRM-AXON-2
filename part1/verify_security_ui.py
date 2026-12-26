"""Actual browser/runtime strict-mode regression; all chats and consent are local fixtures."""
from datetime import date,timedelta
import os
from uuid import uuid4
from unittest.mock import patch
from playwright.sync_api import expect

LIVE=25000


def run(s):
    from django.test import override_settings
    from axon.workflow import Pending
    page=s.page
    # Policy is production-default, exercised here over private loopback.
    # TLS cookie semantics are tested separately against production settings.
    with override_settings(AXON_REQUIRE_BROWSER_BOUND_GUEST=True),patch.object(Pending,"resolve",side_effect=AssertionError("Unexpected external interpretation")):
        cookies={c["name"]:c for c in page.context.cookies()}
        for name in ("axon_part1_session","axon_part1_csrf"):
            assert cookies[name]["httpOnly"] and cookies[name]["sameSite"]=="Lax"
        assert "axon_part1_session" not in page.evaluate("document.cookie") and "axon_part1_csrf" not in page.evaluate("document.cookie")
        page.get_by_label("Профиль").select_option("hotel")
        s.click("Путь гостя")
        with page.expect_response(lambda r:r.url.endswith("/chats") and r.request.method=="POST") as opening:
            s.click("Получить расчёт")
        opened=opening.value
        assert opened.status==200
        guest=opened.json()
        path=s.api_url+"chats/"+guest["id"]
        token_headers={"X-Chat-Token":guest["token"]}
        s.has("Предложение действует")
        detail=page.request.get(path+"?case_id="+guest["case_id"],headers=token_headers)
        assert detail.ok and detail.json()["mode"]=="auto"
        offer=detail.json()["offer"]
        # Same signed token in a different valid CSRF browser is not authority.
        other=page.context.browser.new_context()
        try:
            csrf=other.request.get(s.base+"/api/csrf").json()["csrf"]
            assert other.request.get(path,headers=token_headers).status==403
            stolen=other.request.post(path,data={"action":"accept","case_id":guest["case_id"],"offer_id":offer["id"],
                "fields":{"contact":"synthetic@security.invalid"},"event_id":str(uuid4())},
                headers={**token_headers,"X-CSRFToken":csrf})
            assert stolen.status==403
            assert page.request.get(path,headers=token_headers).json()["stage"]=="offered"
            assert page.request.get(s.api_url+"profiles/hotel",headers=token_headers).status==403
            assert page.request.get(s.base+"/api/part1/memberships",headers=token_headers).status==403
            with page.expect_response(lambda r:r.url==path and r.request.method=="POST") as submitted:
                s.click("Подтвердить заявку")
            assert submitted.value.status==200
            body=page.request.get(path,headers=token_headers).json()
            assert body["stage"]=="requested"
            page.get_by_label("Язык интерфейса").select_option("en")
            expect(page.get_by_label("Interface language")).to_have_value("en")
            assert page.request.get(path,headers=token_headers).json()["stage"]=="requested"
            page.get_by_label("Interface language").select_option("ky")
            expect(page.get_by_label("Интерфейстин тили")).to_have_value("ky")
            page.get_by_label("Интерфейстин тили").select_option("ru")
            section=page.get_by_role("region",name="Изменение заявки гостем")
            expect(section).to_be_visible(timeout=LIVE)
            section.get_by_role("button",name="Отменить заявку").click()
            expect(section).to_contain_text("Запрос на отмену отправлен",timeout=LIVE)
        finally:
            other.close()

        # The actual public guest page opens a keyed chat without staff cookies.
        # In guide-only mode there is deliberately no ordinary composer, so
        # exercise its read-only checker instead; normal mode uses deterministic availability.
        visitor=page.context.browser.new_context()
        try:
            v=visitor.new_page()
            v.goto(s.base+"/part1/chat.html?org=nomad-lab&profile=hotel")
            expect(v.get_by_label("Язык интерфейса",exact=True)).to_be_visible(timeout=LIVE)
            assert v.evaluate("!document.cookie.includes('axon_part1_session=') && !document.cookie.includes('axon_part1_csrf=')")
            composer=v.locator("#wc-text")
            if os.getenv("LAB_NO_INTEGRATIONS")!="1":
                expect(composer).to_be_enabled(timeout=LIVE)
                days=date.today()+timedelta(days=2);end=days+timedelta(days=2)
                composer.fill(f"Есть ли Comfort с {days.isoformat()} по {end.isoformat()} для 2 гостей?")
                with v.expect_response(lambda r:"/chats/" in r.url and r.request.method=="POST") as answered:
                    with v.expect_response(lambda r:r.url.endswith("/chats") and r.request.method=="POST") as entry:
                        v.get_by_role("button",name="Отправить сообщение").click()
                assert entry.value.status==200 and answered.value.status==200
                assert answered.value.json().get("availability",{}).get("decision") in ("available","unavailable","unknown")
                public=entry.value.json();uri=s.api_url+"chats/"+public["id"]
                expect(v.locator(".wc-log")).to_contain_text("Comfort",timeout=LIVE)
                assert visitor.request.get(uri,headers={"X-Chat-Token":public["token"]}).ok
                assert any(c["name"]=="axon_part1_csrf" and c["httpOnly"] for c in visitor.cookies())
                outsider=page.context.browser.new_context()
                try:
                    assert outsider.request.get(uri,headers={"X-Chat-Token":public["token"]}).status==403
                finally:
                    outsider.close()
                v.get_by_label("Язык интерфейса",exact=True).select_option("en")
                expect(v.get_by_role("button",name="Send message")).to_be_visible()
                assert visitor.request.get(uri,headers={"X-Chat-Token":public["token"]}).ok
            else:
                expect(v.get_by_text("Справочник работает без ИИ",exact=False)).to_be_visible()
        finally:
            visitor.close()
        print("PASS: real browser keyed guest form, valid same-browser consent/cancellation, stolen token and mixed staff role denied, cookie HttpOnly, locale, public entry; zero external calls")
