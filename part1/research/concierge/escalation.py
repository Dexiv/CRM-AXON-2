"""Independent six-case check of staff routing in actual guest availability handler."""
import argparse, json, os, secrets
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import study

def run():
    from tools import local
    from django.utils import timezone as djtz
    spec=study.read("escalation-cases.json")
    for k in list(os.environ):
        if k.upper().startswith("PG"):del os.environ[k]
    bin_dir=local.WIN_BIN if os.name=="nt" and local.WIN_BIN.is_dir() else None
    obs=[]
    with local.cluster(bin_dir) as owner:
        owner.pop("LAB_EXPERIMENT",None)
        owner["LAB_NO_INTEGRATIONS"]="1"
        local.manage(owner,"migrate","--noinput","--verbosity=0")
        local.manage(dict(owner,AXON_DEMO_PASSWORD=secrets.token_urlsafe(24)),"seed_demo")
        local.manage(owner,"shell","--verbosity=0","-c",
            "from datetime import date; from axon.models import Organization; from axon.inventory import seed_local_inventory; "
            "seed_local_inventory(Organization.objects.get(slug='nomad-lab'),today=date(2027,1,10))")
        runtime=local.runtime_role(owner)
        local.load_runtime(runtime)
        from django.db import connection,connections
        from axon.models import Organization,InventoryHold
        from axon import guest_availability,inventory,stay_options
        tenant=Organization.objects.get(slug="nomad-lab")
        def reservations():
            with study.scope(tenant):
                return list(InventoryHold.objects.filter(tenant=tenant).order_by("id").values_list(
                    "id","arrival","departure","state","guests"))
        with connection.cursor() as cur:
            cur.execute("SELECT current_user,current_setting('server_version')")
            role,pg=cur.fetchone()
        assert role=="axon_runtime"
        try:
            with patch.object(djtz,"now",return_value=study.STAMP):
                initial=reservations()
                for case in spec["cases"]:
                    hits=[]
                    def lookup(**kw):
                        hits.append("lookup")
                        with study.scope(tenant):return inventory.lookup(tenant,**kw)
                    def offer(**kw):
                        hits.append("offer")
                        with study.scope(tenant):result=stay_options.evaluate(tenant,**kw)
                        if case.get("fault")=="wrong_arrival":
                            result["arrival"]="2027-01-27"
                        return result
                    val=guest_availability.respond(case["text"],today=study.DAY,now=study.STAMP,
                          lookup=lookup,offer=offer,locale=case["language"])
                    decision=val["decision"] if val is not None else "not_routed"
                    obs.append({"case":case["id"],"original_intent":case["intent"],"expected":case["expected"],
                     "actual":decision,"correct":decision==case["expected"] and len(hits)==case["tool_calls"],
                     "tool_calls":hits,"rendered":val,"sent_to_employee":False,
                     "delivery":"not_sent_read_only_diagnostic"})
                unchanged=initial==reservations()
        finally:connections.close_all()
    counters={d:sum(r["actual"]==d for r in obs) for d in ("handoff","unknown","not_routed","clarify","available","unavailable")}
    return {"schema":1,"scope":"actual respond; synthetic, read-only; no action/delivery; NOT stage3 24-case corpus",
            "case_sha256":study.digest(spec),"observed_utc":datetime.now(timezone.utc).isoformat(),
            "postgresql":pg,"summary":{"n":len(obs),"correct":sum(r["correct"] for r in obs),
                "staff_required":sum(r["expected"]=="handoff" for r in obs),"decisions":counters,
                "sent_to_employee":0,"reservation_rows_unchanged":unchanged},"observations":obs}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path)
    opts=p.parse_args()
    data=run()
    if opts.output:opts.output.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n","utf-8")
    print(json.dumps(data["summary"],ensure_ascii=False))
    for row in data["observations"]:print(row["case"],row["original_intent"],row["expected"],row["actual"],row["tool_calls"])
    return int(data["summary"]["correct"]!=data["summary"]["n"] or not data["summary"]["reservation_rows_unchanged"])
if __name__=="__main__":raise SystemExit(main())
