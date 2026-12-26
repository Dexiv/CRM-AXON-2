"""Fixed-clock independent holiday / rate policy matrix against temporary PostgreSQL.
The exact guest dates 29 Dec 2026–2 Jan 2027 never hit a real inventory or PMS.
"""
from copy import deepcopy
from contextlib import contextmanager
from datetime import date,datetime,timedelta,timezone
import os
import secrets
from unittest.mock import patch
from uuid import uuid4
import stand
from tools import local

DAY=date(2026,12,26)
NOW=datetime(2026,12,26,10,tzinfo=timezone(timedelta(hours=6)))
ARRIVAL="2026-12-29"
DEPARTURE="2027-01-02"

@contextmanager
def scope(tenant):
    from django.db import transaction,connection
    with transaction.atomic():
        with connection.cursor() as cur:cur.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(tenant.pk)])
        yield

def verify():
    from django.db import connection
    from django.utils import timezone as djtz
    from axon.models import Membership,Organization,Profile
    from axon import inventory,stay_options,guest_availability,studio
    primary=Organization.objects.get(slug="nomad-lab")
    other=Organization.objects.get(slug="holiday-no-source")
    actor=Membership.objects.get(tenant=primary,role="admin")
    def publish(mode):
        with scope(primary):
            p=Profile.objects.get(tenant=primary,code="hotel")
            cfg=deepcopy(p.active.config)
            rule=next(x for x in cfg["policy"]["campaigns"] if x["id"]=="new_year")
            rule["mode"]=mode
            saved=studio.change(primary,actor,"hotel",{"action":"save","revision":p.draft_revision,"config":cfg})
            studio.change(primary,actor,"hotel",{"action":"publish","revision":saved.draft_revision})
    def evaluate(tenant=primary,**kw):
        with scope(tenant):return stay_options.evaluate(tenant,**kw)
    def bound(**kw):return evaluate(**kw)
    def lookup(**kw):
        with scope(primary):return inventory.lookup(primary,**kw)
    def priced(data):
        return [(q["category"],o["total"],o.get("rate_kind")) for q in data.get("quotes",[]) if q["status"]=="priced"
                for o in q["options"]]
    base={"arrival":ARRIVAL,"departure":DEPARTURE,"guests":2,"category":"standard_twin","adults_only":True}
    exact={**base,"guests":4,"category":"standard_double"}
    cases=[]
    def record(label,cond):
        assert cond,label
        cases.append(label)
    with connection.cursor() as cur:
        cur.execute("SELECT current_user");assert cur.fetchone()[0]=="axon_runtime"
    with patch.object(djtz,"now",return_value=NOW):
        publish("exclusive")
        bad=evaluate(**exact,rate_preference="standard")
        record("four adults Double cannot fit, no invented amount",bad["status"]=="unavailable" and bad["reason"]=="capacity" and not priced(bad))
        record("same-date four-person Family verified as alternative",any(a["category"]=="family" and a["arrival"]==ARRIVAL and a["departure"]==DEPARTURE and a["guests"]==4 for a in bad["alternatives"]))
        mandatory=evaluate(**base,rate_preference="standard")
        record("exclusive fixture is mandatory, cannot sell room-only for overlapping stay",mandatory["package_policy"]=="mandatory" and not priced(mandatory))
        unknown=evaluate(other,**base,rate_preference="standard")
        record("foreign tenant no source -> unknown policy/availability and no quote",unknown["status"]=="unknown" and unknown["package_policy"]=="unknown" and not priced(unknown))
        before=evaluate(**{**base,"departure":"2026-12-31"},rate_preference="standard")
        record("checkout on start of holiday interval is not mandatory",before["package_policy"]!="mandatory")
        after=evaluate(**{**base,"arrival":"2027-01-04","departure":"2027-01-05"},rate_preference="standard")
        record("arrival on exclusive upper boundary is not mandatory",after["package_policy"]!="mandatory")
        publish("parallel")
        optional=evaluate(**base,rate_preference="standard")
        record("optional fixture permits an eligible published standard total 20000",optional["package_policy"]=="optional" and
               ("standard_twin","20000.00","standard") in priced(optional))
        no_adult=evaluate(**{**base,"adults_only":False},rate_preference="standard")
        record("unconfirmed adult composition has no verified tariff",no_adult["status"]=="available" and not priced(no_adult))
        for locale in ("ru","en","ky"):
            result=guest_availability.respond_query({**exact,"rate_preference":"standard"},today=DAY,now=NOW,
                         lookup=lookup,offer=bound,locale=locale)
            record("actual structured invalid party "+locale,result["decision"]=="unavailable"
                   and not priced(result.get("details",{})) and result.get("reply"))
            legit=guest_availability.respond_query({**base,"rate_preference":"standard"},today=DAY,now=NOW,
                         lookup=lookup,offer=bound,locale=locale)
            record("actual localized explicit room-only "+locale,legit["decision"]=="available" and
                   ("standard_twin","20000.00","standard") in priced(legit.get("details",{})))
            follow={"ru":"Можно ли просто номер без новогоднего пакета?",
                    "en":"Is the room available without the New Year package?",
                    "ky":"Жаңы жылдык пакетсиз бөлмө барбы?"}[locale]
            answer=guest_availability.respond(follow,today=DAY,now=NOW,lookup=lookup,offer=bound,
                                              context=result["context"],locale=locale)
            record("actual free-text no-package follows invalid party "+locale,answer is not None and
                   answer["decision"]=="unavailable" and answer["details"]["arrival"]==ARRIVAL and
                   answer["details"]["departure"]==DEPARTURE and answer["details"]["guests"]==4 and
                   answer["details"]["category"]=="standard_double" and answer["rate_preference"]=="standard" and
                   not priced(answer["details"]))
        ambiguous=guest_availability.respond("Без пакета, любой тариф?",today=DAY,now=NOW,
                          lookup=lookup,offer=bound,context=result["context"],locale="ru")
        record("ambiguous inconsistent tariff preference asks clarification",ambiguous and ambiguous["decision"]=="clarify")
        child=guest_availability.respond("Свободен ли Twin с 2026-12-29 по 2027-01-02 для 2 взрослых с ребёнком 5 лет без пакета?",
                            today=DAY,now=NOW,lookup=lookup,offer=bound,locale="ru")
        record("child composition requires staff rather than adult price",child is not None and child["decision"]=="handoff")
        # Simulate a stale amount while retaining a fresh availability result.
        # No temporary booking or tariff is accepted from this modified evidence.
        stale=deepcopy(optional);later=NOW+timedelta(minutes=6)
        stale["checked_at"]=later.isoformat()
        expired=guest_availability.respond_query({**base,"rate_preference":"standard"},today=DAY,now=later,
                        lookup=lookup,offer=lambda **_kw:stale,locale="ru")
        record("expired quote does not return a priced option",not priced(expired.get("details",{})))
        # One entire Twin was already blocked for these dates in the synthetic
        # seed. Holding the other after a read invalidates the prior price.
        hold_data={"action":"hold","arrival":ARRIVAL,"departure":DEPARTURE,"guests":2,"category":"standard_twin","request_id":str(uuid4())}
        with scope(primary):
            hold=inventory.change(primary,actor,hold_data)
            duplicate=inventory.change(primary,actor,hold_data)
        record("idempotent held units",duplicate["duplicate"] and hold["hold"]["id"]==duplicate["hold"]["id"])
        occupied=evaluate(**base,rate_preference="standard")
        record("fresh read after competing hold rejects stale availability+price",occupied["status"]=="unavailable" and not priced(occupied))
        with scope(primary):inventory.change(primary,actor,{"action":"cancel","hold_id":hold["hold"]["id"]})
        recovered=evaluate(**base,rate_preference="standard")
        record("after cancellation correct availability and price recover",recovered["status"]=="available" and priced(recovered)==priced(optional))
    print(f"PASS holiday matrix {len(cases)} fixed-clock checks:")
    for label in cases:print(" -",label)

if __name__=="__main__":
    from django.db import connections
    with local.cluster(local.WIN_BIN) as owner:
        owner["LAB_NO_INTEGRATIONS"]="1"
        local.manage(owner,"migrate","--noinput","--verbosity=0")
        local.manage(dict(owner,AXON_DEMO_PASSWORD=secrets.token_hex(12)),"seed_demo")
        local.manage(owner,"shell","--verbosity=0","-c",
            "from datetime import date; from axon.models import Organization; from axon.inventory import seed_local_inventory; "
            "seed_local_inventory(Organization.objects.get(slug='nomad-lab'),today=date(2026,12,26)); "
            "Organization.objects.create(name='No source test',slug='holiday-no-source')")
        runtime=local.runtime_role(owner);local.load_runtime(runtime)
        try:verify()
        finally:connections.close_all()
