"""Normal/demo browser smoke against the disposable stand, not live services."""
import os
import secrets
from unittest.mock import patch
from uuid import uuid4
from playwright.sync_api import expect
from verify_flows import guest_post,relogin


def run(s):
    from axon.core import openai_provider
    from stand_channels import ModelBudget,make_gemini_post,model_env,MODEL_RUNTIME,reset_model_observations
    p=s.page
    p.set_default_timeout(12000)
    # Actual owner ID of the disposable synthetic stand, never read a private
    # environment file. Stand verifies roles on the HTTP endpoints.
    tenant_id=s.owner_sql("SELECT id FROM axon_organization WHERE slug='nomad-lab'")[0][0]
    offline=os.getenv("LAB_NO_INTEGRATIONS")=="1"
    path=s.api_url+"part1/operations"
    queries=[]
    p.on("request",lambda request:queries.append(1) if request.url==path else None)
    s.click("Сводка")
    panel=p.locator("details.ops-diagnostic")
    expect(panel.locator("summary")).to_have_text("Операционная диагностика")
    assert not queries
    panel.locator("summary").click()
    assert not queries
    with p.expect_response(lambda response:response.url==path) as first:
        panel.get_by_role("button",name="Проверить состояние").click()
    assert first.value.status==200
    initial=first.value.json()
    assert initial["provider"]["state"]==("offline" if offline else "not_configured"),initial["provider"]
    expect(panel.get_by_text("Намеренно офлайн" if offline else "Не настроен",exact=True)).to_be_visible()
    expect(panel.locator("table")).to_be_visible()

    if not offline:
        calls=[]; budget=ModelBudget(1)
        def fake(*args,**kw):
            calls.append(1);return 429,b'{"error":{"message":"SYNTHETIC-PRIVATE-OPS-RESULT"}}'
        adapter=make_gemini_post("gemini-synthetic",exchange=fake,budget=budget)
        reset_model_observations()
        with patch.dict(os.environ,model_env("synthetic-never-real-key","gemini-synthetic",tenant_id)),patch.object(openai_provider,"_post",adapter),patch.dict(MODEL_RUNTIME,{"provider":"gemini","model":"gemini-synthetic","budget":budget}):
            chat=s.post("chats",{"profile":"hotel","opening_key":secrets.token_hex(32)}).json()
            event=str(uuid4())
            body={"action":"message","text":"Can you recommend a trip itinerary?","event_id":event,"case_id":chat["case_id"]}
            for i in range(2):
                response=guest_post(s,chat["id"],body,chat["token"])
                assert response.status==200,response.status
                answer=response.json()
                assert answer["mode"]=="waiting",(i,answer["mode"],len(calls),answer.get("availability",{}).get("decision"))
                if i:assert answer.get("duplicate")
            assert len(calls)==budget.attempts==1
            with p.expect_response(lambda r:r.url==path) as refresh:
                panel.get_by_role("button",name="Проверить состояние").click()
            assert refresh.value.status==200
            snapshot=refresh.value.json()
            assert snapshot["provider"]["state"]=="observed_failure"
            assert snapshot["provider"]["observation"]["reserved_submissions"]==1
            assert snapshot["queues"]["waiting_conversations"]["count"]==1
            assert "inspect_provider" in snapshot["actions"]
            assert "SYNTHETIC-PRIVATE-OPS-RESULT" not in refresh.value.text()
            assert "synthetic-never-real-key" not in refresh.value.text()
            expect(panel.get_by_text("Последнее наблюдение: ошибка",exact=True)).to_be_visible()
            expect(panel.get_by_text("Требуется техническая проверка",exact=True)).to_be_visible()
        reset_model_observations()

    for lang,title in (("en","Operations diagnostics"),("ky","Операциялык диагностика"),("ru","Операционная диагностика")):
        p.locator(".ax-locale select").first.select_option(lang)
        expect(panel.locator("summary")).to_have_text(title)
        expect(panel.locator("table")).to_be_visible()
    for width in (320,390,768):
        p.set_viewport_size({"width":width,"height":850})
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),width
    p.set_viewport_size({"width":1366,"height":850})
    assert p.request.get(path,headers={"X-Chat-Token":"fake-guest"}).status==403
    relogin(s,"employee_b")
    s.click("Сводка")
    expect(p.locator("details.ops-diagnostic")).to_have_count(0)
    assert p.request.get(path).status==403
    relogin(s,"admin2")
    assert p.request.get(path).status==403
    relogin(s,"demo")
    print("PASS OPERATIONS UI: admin read-on-demand, no automatic polling, "
          +("intentional offline" if offline else "fake 429 -> waiting, duplicate sends no new provider request, redacted failure evidence")
          +"; employee/foreign/guest header denied, RU/KY/EN, 320/390/768px, zero external calls.",flush=True)
