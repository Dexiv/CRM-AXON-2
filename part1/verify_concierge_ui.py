"""Stage 3 UI acceptance: local-only trilingual concierge, verified prices and alternatives."""
from datetime import date,timedelta
from pathlib import Path
from urllib.parse import urlsplit
import re
from playwright.sync_api import expect

def run(s):
    assert urlsplit(s.base).hostname in {"127.0.0.1","localhost","::1"}
    staff=s.page
    out=Path(__file__).resolve().parent/"checks"
    out.mkdir(exist_ok=True)
    nav=staff.get_by_role("navigation",name="Основные разделы")
    nav.get_by_role("button",name="Номерной фонд",exact=True).click()
    inv=staff.locator(".inv-staff")
    expect(inv.get_by_text("Учебный фонд",exact=True)).to_be_visible()
    today=date.fromisoformat(inv.locator("#staff-stay-arrival").input_value())-timedelta(days=1)
    first,last=(today+timedelta(days=11)).isoformat(),(today+timedelta(days=13)).isoformat()
    start,end=(today+timedelta(days=1)).isoformat(),(today+timedelta(days=5)).isoformat()
    # Staff sees the same quote, with no rate until adults are explicitly confirmed.
    inv.locator("#staff-stay-arrival").fill(first);inv.locator("#staff-stay-departure").fill(last)
    inv.get_by_label("Категория номера",exact=True).select_option("standard_twin")
    inv.get_by_role("button",name="Проверить наличие",exact=True).click()
    expect(inv.get_by_text("Подтверждённого тарифа нет",exact=True)).to_be_visible()
    inv.get_by_role("checkbox",name="Все указанные гости — взрослые",exact=False).check()
    inv.get_by_role("button",name="Проверить наличие",exact=True).click()
    expect(inv.locator(".inv-rate strong").first).to_contain_text(re.compile(r"10[\s,.]?000 KGS"))
    inv.get_by_label("Язык проверки",exact=True).select_option("en")
    expect(inv.get_by_role("heading",name="Room inventory",exact=True)).to_be_visible()
    expect(inv.get_by_text("Total for the stay",exact=True)).to_be_visible()
    expect(inv.locator(".inv-rate strong").first).to_contain_text("10,000 KGS")
    inv.get_by_label("Availability language",exact=True).select_option("ky")
    expect(inv.get_by_role("heading",name="Бөлмөлөр фонду",exact=True)).to_be_visible()
    expect(inv.get_by_text("Жалпы жашоо акысы",exact=True)).to_be_visible()
    # Restore Russian for the surrounding CRM and retain a separate new screenshot.
    inv.get_by_label("Текшерүү тили",exact=True).select_option("ru")
    expect(inv.get_by_text("Всего за проживание",exact=True)).to_be_visible()
    staff.screenshot(path=out/"nomad-concierge-staff.png",animations="disabled",full_page=True)
    ctx=staff.context.browser.new_context(viewport={"width":390,"height":844},locale="en-GB")
    try:
        guest=ctx.new_page()
        posts=[]
        guest.on("request",lambda r:posts.append(r.post_data_json) if r.method=="POST" and r.url.endswith("/availability/ask") else None)
        guest.goto(s.base+"/part1/chat.html?org=nomad-lab&profile=hotel")
        widget=guest.locator(".inv-public")
        widget.locator("summary").click()
        widget.locator("#guest-stay-arrival").fill(first);widget.locator("#guest-stay-departure").fill(last)
        widget.locator("#inv-guest-category").select_option("standard_twin")
        widget.get_by_role("checkbox",name="Все указанные гости — взрослые",exact=False).check()
        def check(button):
            with guest.expect_response(lambda r:r.url.endswith("/availability/ask") and r.request.method=="POST") as got:
                widget.get_by_role("button",name=button,exact=True).click()
            assert got.value.ok,got.value.text()
            return got.value.json()
        r=check("Проверить по фонду");assert r["decision"]=="available",r
        expect(widget.locator(".inv-rate strong").first).to_contain_text(re.compile(r"10[\s,.]?000 KGS"))
        widget.get_by_label("Язык проверки").select_option("en")
        r=check("Check demo inventory");assert r["decision"]=="available",r
        expect(widget.get_by_text("Total for the stay",exact=True)).to_be_visible()
        expect(widget.locator(".inv-rate strong").first).to_contain_text("10,000 KGS")
        widget.get_by_label("Availability language").select_option("ky")
        r=check("Фонд боюнча текшерүү");assert r["decision"]=="available",r
        expect(widget.get_by_text("Жалпы жашоо акысы",exact=True)).to_be_visible()
        # Near-date consent is required for nearby alternatives.
        widget.get_by_label("Текшерүү тили").select_option("en")
        widget.locator("#guest-stay-arrival").fill(start);widget.locator("#guest-stay-departure").fill(end)
        widget.get_by_role("checkbox",name="Search nearby dates, ±3 days").check()
        r=check("Check demo inventory");assert r["decision"]=="unavailable",r
        expect(widget.get_by_role("region",name="Verified alternatives")).to_be_visible()
        assert any(a["kind"]=="dates" for a in r["details"]["alternatives"])
        alt=widget.get_by_role("button",name="Choose and recheck",exact=True).first
        with guest.expect_response(lambda res:res.url.endswith("/availability/ask") and res.request.method=="POST") as rec:
            alt.click()
        assert rec.value.ok and rec.value.json()["decision"]=="available"
        assert posts[-1]["query"]["guests"]==2
        # Public context is explicit, no model/provider or guest session creation.
        widget.get_by_role("button",name="In your own words",exact=True).click()
        widget.get_by_label("Your question").fill("Is a room available?")
        r=check("Check demo inventory");assert r["decision"]=="clarify" and r.get("context_token")
        widget.get_by_role("button",name="Continue question",exact=True).click()
        expect(widget.get_by_label("Your question")).to_be_focused()
        widget.get_by_label("Your question").fill(f"Standard Twin from {first} to {last} for 2 adults")
        r=check("Check demo inventory");assert r["decision"]=="available",r
        assert posts[-1].get("context_token")
        widget.get_by_label("Availability language").select_option("ky")
        widget.get_by_role("button",name="Мейманканага качан кирсе болот?",exact=True).click()
        expect(widget.get_by_label("Сурооңуз")).to_have_value("Мейманканага качан кирсе болот?")
        info=check("Фонд боюнча текшерүү");assert info["decision"]=="information",info
        expect(widget.get_by_text("Текшерилген маалымдама",exact=True)).to_be_visible()
        expect(widget.locator(".inv-rate")).to_have_count(0)
        assert "16:00" in widget.locator(".inv-answer").inner_text()
        for width in (320,390,768,1392):
            guest.set_viewport_size({"width":width,"height":900})
            assert guest.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),width
        guest.set_viewport_size({"width":390,"height":844})
        widget.screenshot(path=out/"nomad-concierge-guest-mobile.png",animations="disabled")
        assert not ctx.storage_state().get("origins",[]) or all("nomadcamp.kg" not in item["origin"] for item in ctx.storage_state()["origins"])
        # No real handoff is offered in guide-only; there is no conversation to send.
        expect(widget.get_by_role("button",name="Учурдагы чатты кызматкерге берүү")).to_have_count(0)
    finally:
        ctx.close()
    print("PASS: staff and guest three languages; verified total/nightly KGS, price consent, alternatives recheck, explicit signed follow-up and reviewed FAQ; 320–1392px.",flush=True)

