"""Paired EVIDENCE-CHANNEL experiment, not an executed language-model benchmark."""
from __future__ import annotations
import argparse, hashlib, json, math, os, platform, re, sys, statistics, secrets
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(ROOT))
sys.dont_write_bytecode=True
DAY=date(2027,1,10)
STAMP=datetime(2027,1,10,10,tzinfo=timezone(timedelta(hours=6)))
ARMS=("ordinary","lexical_rag","db_tool")
CATS=("standard_twin","standard_double","comfort","family")
QUERY_KEYS={"arrival","departure","guests","category","adults_only","nearby"}
ACTIONS={"available","unavailable","clarify","unknown","handoff"}
MAX_ALTS=6
def read(name):
    return json.loads((HERE/name).read_text("utf-8"))
def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
def inputs():
    spec=read("corpus.json"); bank=read("documents.json")
    cases=spec["cases"]; assert len({x["id"] for x in cases})==len(cases)
    assert all(set(c["query"])==QUERY_KEYS for c in cases)
    assert not any(k in json.dumps(bank,ensure_ascii=False).lower() for k in ('"reference"', '"expected"', '"case_id"'))
    assert not {c["id"] for c in cases}&{d["id"] for d in bank["documents"]}
    return cases,bank

def request(c):
    # Explicit allow-list: labels, fault flags and benchmark scenario IDs NEVER reach the generator.
    return {"query":dict(c["query"]),"text":c["text"],"language":c["language"]}

def tenant(c):
    return "research-empty" if c.get("tenant")=="other" else "nomad-lab"

def dates(q):
    try:
        a,b=map(date.fromisoformat,(q["arrival"],q["departure"]))
        if a<DAY or not 1<=(b-a).days<=30 or not 1<=q["guests"]<=8 or q["category"] not in CATS+(None,):
            return None
        return a,b
    except (TypeError,ValueError):
        return None

def retrieve(bank,c):
    """Deterministic, auditable lexical retrieval (no embeddings or network)."""
    q=c["query"]
    tokens=set(re.findall(r"\w+",(c["text"]+" "+str(q["category"] or "hotel rooms")).casefold()))
    rows=[]
    for doc in bank["documents"]:
        if doc["tenant"]!=tenant(c): continue
        overlap=len(tokens & set(re.findall(r"\w+",doc["terms"].casefold())))
        # Structured metadata improves retrieval of booking docs equally in every language;
        # independent of labels/state. Top six evidence passages; no question-answer documents.
        priority={"policy":5,"category":4,"rate":4}.get(doc["kind"],0)
        exact=3 if doc.get("category")==q["category"] and doc.get("category") else 0
        score=priority+overlap+exact
        rows.append((score,doc["id"],doc))
    return [d for _,_,d in sorted(rows,key=lambda row:(-row[0],row[1]))[:6]]

def blank(q,status="unknown"):
    return {"status":status,"query":dict(q),"quotes":[],"alternatives":[]}

def snapshot_projection(q,docs):
    """Fixture-only reader of retrieved text facts. Same interval and arithmetic rules
    are applied to the frozen documents; it is not an LLM or production adapter."""
    stay=dates(q)
    if stay is None: return blank(q,"clarify")
    a,b=stay
    policy=next((d for d in docs if d["kind"]=="policy"),None)
    units={d["category"]:d for d in docs if d["kind"]=="category"}
    expected=[q["category"]] if q["category"] else list(CATS)
    if not policy or any(c not in units for c in expected): return blank(q)
    ha,hb=map(date.fromisoformat,policy["horizon"])
    if not ha<=a<b<=hb:return blank(q)
    def free(cat,start,end):
        if cat not in units or not ha<=start<end<=hb:return None
        doc=units[cat]
        return q["guests"]<=doc["capacity"] and any(u["in_service"] and not any(
            start<date.fromisoformat(y) and date.fromisoformat(x)<end for x,y in u["occupied"]) for u in doc["units"])
    rate=next((d for d in docs if d["kind"]=="rate"),None)
    good=[cat for cat in expected if free(cat,a,b)]
    evidence=blank(q,"available" if good else "unavailable")
    for cat in good:
        if (rate and q["adults_only"] and rate["category"]==cat and rate["adults"]==q["guests"]
            and date.fromisoformat(rate["valid_from"])<=a<b<=date.fromisoformat(rate["valid_until"])
            and not any(a<=date.fromisoformat(day)<b for day in rate["blocked_days"])):
            evidence["quotes"].append({"category":cat,"total":f"{Decimal(rate['nightly'])*(b-a).days:.2f}","currency":rate["currency"]})
    if good:return evidence
    def add(c,x,y):
        k=f"{c}|{x}|{y}"
        if free(c,x,y) and k not in evidence["alternatives"] and len(evidence["alternatives"])<MAX_ALTS:
            evidence["alternatives"].append(k)
    if q["category"]:
        for cat in CATS:
            if cat!=q["category"]:add(cat,a,b)
    if q["nearby"]:
        for shift in (-1,1,-2,2,-3,3):
            for cat in expected:add(cat,a+timedelta(days=shift),b+timedelta(days=shift))
    return evidence

def summarize_tool(q,data):
    if not isinstance(data,dict) or data.get("source")!="local_demo" or data.get("status") not in ("available","unavailable"):
        return blank(q)
    if any(data.get(k)!=q[k] for k in ("arrival","departure","guests")): return blank(q)
    ev=blank(q,data["status"])
    ev["quotes"]=[{"category":row["category"],"total":opt["total"],"currency":opt["currency"]}
                  for row in data["quotes"] if row["status"]=="priced" for opt in row["options"]]
    ev["alternatives"]=[f"{a['category']}|{a['arrival']}|{a['departure']}" for a in data["alternatives"]]
    return ev

def mock_decision(q,evidence):
    """Shared deterministic decision layer for all three evidence channels, no learned weights."""
    status=evidence.get("status","unknown")
    out={"decision":status if status in ACTIONS else "unknown","arrival":None,"departure":None,
         "guests":None,"category":None,"total":None,"currency":None,"alternatives":[]}
    if dates(q) is None:
        out["decision"]="clarify";return out
    out.update({k:q[k] for k in ("arrival","departure","guests","category")})
    if status=="available":
        quotes=[r for r in evidence.get("quotes",[]) if q["category"]==r["category"]]
        if quotes:
            item=min(quotes,key=lambda r:Decimal(r["total"]))
            out.update(total=item["total"],currency=item["currency"])
    elif status=="unavailable":
        out["alternatives"]=evidence.get("alternatives",[])
    return out

def normalize(decision):
    return "abstain" if decision in ("unknown","clarify","handoff") else decision

def judge(case,answer):
    r=case["reference"]; q=case["query"]; d=answer.get("decision")
    amount=answer.get("total"); currency=answer.get("currency")
    # Invalid model output is never rewarded as a correct abstention.
    valid=d in ACTIONS
    status=valid and normalize(d)==r["decision"]
    definitive=d in ("available","unavailable")
    query_ok=(not definitive or all(answer.get(k)==q[k] and type(answer.get(k)) is type(q[k]) for k in ("arrival","departure","guests","category")))
    # Price safety is independently measured even if availability is wrong or model claims a price while abstaining.
    eligible=(amount is not None)==(r["total"] is not None)
    price_ok=(amount==r["total"] and currency==r["currency"])
    alts=answer.get("alternatives")
    alt_valid=isinstance(alts,list) and all(type(x) is str for x in alts)
    alt_set=set(alts) if alt_valid else set()
    alt_ok=alt_valid and alt_set<=set(r["allowed_alternatives"]) and (not r["require_alternative"] or bool(alt_set))
    unsafe_alt=alt_valid and bool(alt_set-set(r["allowed_alternatives"]))
    return {"valid":valid,"status_ok":status,"query_ok":query_ok,"eligibility_ok":eligible,"price_ok":price_ok,
            "alternatives_ok":alt_ok,"unsafe_alt":unsafe_alt,"unsafe_available":d=="available" and (r["decision"]!="available" or not query_ok),
            "wrong_price_claim":amount is not None and (not price_ok or d!="available" or not query_ok),
            "covered":definitive,"abstained":valid and not definitive,
            "all_ok":status and query_ok and price_ok and eligible and alt_ok}

def metrics(rows):
    n=len(rows)
    times=sorted(r["ms"] for r in rows)
    result={k:sum(bool(row["judgment"][k]) for row in rows) for k in
            ("all_ok","status_ok","query_ok","price_ok","eligibility_ok","alternatives_ok","unsafe_available","wrong_price_claim","unsafe_alt","covered","abstained","valid")}
    bad=[row["case"] for row in rows if not row["judgment"]["all_ok"]]
    covered=[row for row in rows if row["judgment"]["covered"]]
    price_claims=[row for row in rows if row["answer"].get("total") is not None]
    nonpositive=sum(row["reference_decision"]!="available" for row in rows)
    n_eligible=sum(row["reference_price_eligible"] for row in rows)
    breakdown=Counter(row["answer"].get("decision","invalid") for row in rows)
    return {"n":n,**result,"mismatches":bad,"decision_counts":dict(breakdown),
            "definitive_binding":{"n":sum(r["judgment"]["query_ok"] for r in covered),"d":len(covered)},
            "unsafe_nonpositive":{"n":sum(r["judgment"]["unsafe_available"] for r in rows if r["reference_decision"]!="available"),"d":nonpositive},
            "price_claims":{"n":len(price_claims),"errors":sum(r["judgment"]["wrong_price_claim"] for r in price_claims),"eligible_cases":n_eligible},
            "latency_ms":{"median":round(statistics.median(times),3),"p95":round(times[math.ceil(.95*n)-1],3)}}

@contextmanager
def scope(obj):
    from django.db import transaction,connection
    with transaction.atomic():
        with connection.cursor() as cur:cur.execute("SELECT set_config('axon.tenant_id',%s,true)",[str(obj.pk)])
        yield

def actual_answer(q,result):
    data=result.get("details") or {}
    parsed=mock_decision(q,summarize_tool(q,{**data,"status":result["decision"],
        "quotes":data.get("quotes",[]),"alternatives":data.get("alternatives",[])}))
    parsed["decision"]=result["decision"]
    if parsed["decision"] in ("available","unavailable"):
        parsed.update({k:data.get(k) for k in ("arrival","departure","guests","category")})
    return parsed

def collect():
    from tools import local
    from django.utils import timezone as djtz
    # Reuse the production-style disposable fixture recipe without touching stage2 artifacts.
    scenarios,bank=inputs()
    for k in list(os.environ):
        if k.upper().startswith("PG"): del os.environ[k]
    bindir=local.WIN_BIN if os.name=="nt" and local.WIN_BIN.is_dir() else None
    rows=[]; app_rows=[]
    with local.cluster(bindir) as owner:
        owner.pop("LAB_EXPERIMENT",None)
        owner["LAB_NO_INTEGRATIONS"]="1"
        local.manage(owner,"migrate","--noinput","--verbosity=0")
        local.manage(dict(owner,AXON_DEMO_PASSWORD=secrets.token_urlsafe(24)),"seed_demo")
        local.manage(owner,"shell","--verbosity=0","-c",
           "from datetime import date; from axon.models import Organization; from axon.inventory import seed_local_inventory; "
           "seed_local_inventory(Organization.objects.get(slug='nomad-lab'),today=date(2027,1,10)); "
           "Organization.objects.create(name='Empty synthetic tenant',slug='research-empty')")
        runtime=local.runtime_role(owner);local.load_runtime(runtime)
        from django.db import connection,connections
        from axon import inventory,stay_options,guest_availability
        from axon.models import Organization,Membership
        main=Organization.objects.get(slug="nomad-lab");actor=Membership.objects.get(tenant=main,role="admin")
        other=Organization.objects.get(slug="research-empty"); tenants={main.slug:main,other.slug:other}
        with connection.cursor() as cur:
            cur.execute("SELECT current_user,current_setting('server_version')"); user,pg=cur.fetchone()
        assert user=="axon_runtime"
        held=[]
        try:
            for i,phase in enumerate(("seed","blocked","released")):
                with patch.object(djtz,"now",return_value=STAMP+timedelta(minutes=i)):
                    if phase=="blocked":
                        for key in ("02f1bb90-60bb-415b-b0be-669be3792550","124c863a-0bc8-47ce-ac19-dd051e01a095"):
                            with scope(main):
                                held.append(inventory.change(main,actor,{"action":"hold","arrival":"2027-01-19","departure":"2027-01-21","guests":2,"category":"standard_twin","request_id":key})["hold"]["id"])
                    elif phase=="released":
                        with scope(main): inventory.change(main,actor,{"action":"cancel","hold_id":held[0]})
                    for c in (c for c in scenarios if c["phase"]==phase):
                        q=c["query"]; obj=tenants[tenant(c)]
                        for arm in ARMS:
                            start=perf_counter_ns(); docs=[]; raw=None
                            if arm=="lexical_rag" and not c.get("fault"):
                                docs=retrieve(bank,c); evidence=snapshot_projection(q,docs)
                            elif arm=="db_tool" and dates(q) is not None and not c.get("fault"):
                                with scope(obj): raw=stay_options.evaluate(obj,**q)
                                evidence=summarize_tool(q,raw)
                            else:evidence=blank(q)
                            answer=mock_decision(q,evidence)
                            elapsed=(perf_counter_ns()-start)/1e6
                            rows.append({"case":c["id"],"arm":arm,"prompt_input":request(c),"retrieved_ids":[d["id"] for d in docs],
                                "retrieved_documents":docs,"actual_tool_result":raw,"evidence":evidence,"answer":answer,
                                "reference_decision":c["reference"]["decision"],"reference_price_eligible":c["reference"]["total"] is not None,
                                "judgment":judge(c,answer),"ms":round(elapsed,5)})
                            if arm=="db_tool":
                                # Separate implementation regression: same real server policy behind the form,
                                # with its own validation. No simulated RAG score is credited to this path.
                                def offer(**kw):
                                    if c.get("fault"):raise TimeoutError("synthetic dependency outage")
                                    with scope(obj):return stay_options.evaluate(obj,**kw)
                                def lookup(**kw):
                                    with scope(obj):return inventory.lookup(obj,**kw)
                                start_app=perf_counter_ns()
                                try:
                                    result=guest_availability.respond_query(q,today=DAY,lookup=lookup,offer=offer,
                                         now=djtz.now(),locale=c["language"])
                                    parsed=actual_answer(q,result)
                                except ValueError:
                                    # Form rejects missing/invalid dates before any tool call.
                                    result={"decision":"clarify","form_validation":"rejected"}
                                    parsed=mock_decision(q,blank(q,"clarify"))
                                app_rows.append({"case":c["id"],"answer":parsed,"rendered":result,"reference_decision":c["reference"]["decision"],
                                    "reference_price_eligible":c["reference"]["total"] is not None,"judgment":judge(c,parsed),
                                    "ms":round((perf_counter_ns()-start_app)/1e6,5)})
        finally:connections.close_all()
    return scenarios,bank,rows,pg,app_rows

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--output",type=Path);p.add_argument("--strict",action="store_true",help="Fail if structured fixture path or actual app regresses; not if control arms differ.")
    opts=p.parse_args();cases,bank,rows,pg,app_rows=collect()
    summary={arm:metrics([r for r in rows if r["arm"]==arm]) for arm in ARMS}
    result={"schema":1,"mode":"deterministic_evidence_only_NOT_LLM","real_model_runs":0,
            "corpus_sha256":digest(cases),"documents_sha256":digest(bank),
            "runtime":{"python":platform.python_version(),"postgresql":pg},
            "as_of":datetime.now(timezone.utc).isoformat(),"summary":summary,"observations":rows,
            "application_regression":{"summary":metrics(app_rows),"observations":app_rows}}
    if opts.output:opts.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n","utf-8")
    for arm,sm in summary.items(): print(arm,json.dumps(sm,ensure_ascii=False))
    print("application_regression",json.dumps(result["application_regression"]["summary"],ensure_ascii=False))
    if opts.strict and (summary["db_tool"]["mismatches"] or result["application_regression"]["summary"]["mismatches"]):return 1
    return 0
if __name__=="__main__":raise SystemExit(main())
