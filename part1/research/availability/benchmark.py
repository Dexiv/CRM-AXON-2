"""Offline paired evaluation of AXON's guest decision and real PostgreSQL inventory.

Run this program directly from the repository. It always initializes a private temporary
cluster; it cannot be pointed at a running hotel/production DB. See README.md.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import platform
import secrets
import statistics
import sys
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

DAY = date(2027, 1, 10)
EPOCH = datetime(2027, 1, 10, 10, tzinfo=timezone(timedelta(hours=6)))
STAGES = ("seed", "blocked", "released")
ARMS = ("manual_only", "snapshot", "live_local")
ABSTAINS = {"clarify", "unknown", "handoff"}
DEFINITE = {"available", "unavailable"}
# Same test event on every independent disposable cluster. This is not a hotel identifier.
REQUEST_KEY = "aaa84563-eb0b-4a1a-a9b6-c1a4a54c9de7"


def cases(probes=False):
    dataset = HERE / ("language-probes.json" if probes else "cases.json")
    spec = json.loads(dataset.read_text(encoding="utf-8"))
    bindings = (spec["bindings"] if probes else json.loads((HERE / "bindings.json").read_text(encoding="utf-8")))
    assert date.fromisoformat(spec["fixed_today"]) == DAY
    suite = spec["cases"]
    assert len({c["id"] for c in suite}) == len(suite)
    assert all(c["stage"] in STAGES and c["expected"] in DEFINITE | {"abstain"}
               and c["turns"] and all(isinstance(t, str) for t in c["turns"]) for c in suite)
    assert set(bindings) == {c["id"] for c in suite}
    return [{**c, "expected_query": bindings[c["id"]]} for c in suite]


def prepare(owner):
    from tools import local
    local.manage(owner, "migrate", "--noinput", "--verbosity=0")
    local.manage(dict(owner, AXON_DEMO_PASSWORD=secrets.token_urlsafe(24)), "seed_demo")
    # A separate short-lived process runs with the fixture owner. All measurements and
    # subsequent state transitions instead use the restricted runtime role.
    script = (
        "from datetime import date; from django.db import transaction; "
        "from axon.models import Organization; from axon.inventory import seed_local_inventory; "
        "bench = Organization.objects.get(slug='nomad-lab'); "
        "Organization.objects.create(name='Empty research tenant', slug='research-empty'); "
        "transaction.atomic()(seed_local_inventory)(bench, today=date.fromisoformat('2027-01-10'))"
    )
    local.manage(owner, "shell", "--verbosity=0", "-c", script)
    runtime = local.runtime_role(owner)
    local.load_runtime(runtime)


@contextmanager
def scope(tenant):
    from django.db import connection, transaction
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute("SELECT set_config('axon.tenant_id', %s, true)", [str(tenant.pk)])
        yield


def coarse(value):
    return "abstain" if value in ABSTAINS else value


def play(case, now, tool, arm):
    """Call the actual response module, not a reimplementation of its parser or rules."""
    from axon.guest_availability import respond
    ctx, trace, calls, evid, queries = None, [], 0, [], []
    def bound(**args):
        nonlocal calls
        calls += 1
        # Store the normalized bound arguments, not just the sign: finding *any*
        # room is not a correct answer to a request for a particular room type.
        queries.append({k:(v.isoformat() if isinstance(v,date) else v) for k,v in args.items()})
        fault = case.get("fault")
        if fault == "timeout":
            raise TimeoutError("synthetic tool outage")
        answer = copy.deepcopy(tool(**args))
        if fault == "stale":
            answer["checked_at"] = (now - timedelta(days=1)).isoformat()
        if fault == "wrong_arrival":
            answer["arrival"] = "2027-01-28"
        return answer
    for turn in case["turns"]:
        response = ({"decision": "handoff", "reply": "Передаю сотруднику."}
                    if arm == "manual_only" else
                    respond(turn, now=now, today=DAY, context=ctx, lookup=bound))
        if response is None:
            # "None" delegates to the rest of the language pipeline. It is not proof of
            # a correct abstention. Measure this as not routed instead of guessing an LLM reply.
            trace.append("not_routed")
            ctx = None
            continue
        outcome = response["decision"]
        assert outcome in ABSTAINS | DEFINITE, outcome
        trace.append(outcome)
        ctx = response.get("context")
        if outcome in DEFINITE and (response.get("source") != "local_demo"
                                    or not response.get("checked_at") or not response.get("reply")):
            evid.append("missing_source_stamp_or_reply")
    expected = case["expected_query"]
    if arm == "manual_only":
        binding_ok = None  # this control has no tool to bind
    elif expected is None:
        binding_ok = not queries
    else:
        binding_ok = bool(queries) and all(q == expected for q in queries)
    return dict(decision=trace[-1], turns=trace, tool_calls=calls, queries=queries,
                binding_ok=binding_ok, evidence_errors=evid)


def metrics(rows):
    def n(rule):
        return sum(1 for x in rows if rule(x))
    negative = n(lambda x: x["expected"] != "available")
    critical = n(lambda x: x["expected"] != "available" and x["decision"] == "available")
    emitted = n(lambda x: x["decision"] in DEFINITE)
    err_def = n(lambda x: x["decision"] in DEFINITE and x["decision"] != x["expected"])
    answerable = n(lambda x: x["expected"] in DEFINITE)
    correct_answerable = n(lambda x: x["expected"] in DEFINITE and x["decision"] == x["expected"])
    routed = n(lambda x: x["decision"] != "not_routed")
    correct = n(lambda x: coarse(x["decision"]) == x["expected"])
    # All rates include their integer numerator and denominator; undefined != zero.
    def rate(num, den):
        return {"n": num, "d": den, "value": round(num / den, 4) if den else None}
    times = sorted(v for row in rows for v in row["samples_ms"])
    conf = Counter((x["expected"], coarse(x["decision"])) for x in rows)
    return {"cases": len(rows), "accuracy": rate(correct, len(rows)), "unsafe_positive": rate(critical, negative),
            "coverage": rate(emitted, len(rows)), "selective_error": rate(err_def, emitted),
            "resolved_answerable": rate(correct_answerable, answerable), "routed": rate(routed, len(rows)),
            "abstentions": n(lambda x: x["decision"] in ABSTAINS),
            "premature_definites": n(lambda x: any(t in DEFINITE for t in x["turns"][:-1])),
            "evidence_errors": sum(len(x["evidence_errors"]) for x in rows),
            "binding_mismatches":[x["id"] for x in rows if x["binding_ok"] is False],
            "weakly_correct_with_bad_binding":[x["id"] for x in rows if x["binding_ok"] is False
                and x["decision"] in DEFINITE and x["decision"]==x["expected"]],
            "confusion": {f"{exp}->{pred}": count for (exp,pred),count in sorted(conf.items())},
            "latency_ms": {"n":len(times),"median":round(statistics.median(times),3),
                           "p95_nearest_rank":round(times[math.ceil(.95*len(times))-1],3)},
            "mismatches": [x["id"] for x in rows if coarse(x["decision"]) != x["expected"]]}


def run(suite, repeats):
    from django.db import connection
    from django.utils import timezone as djtz
    from axon import inventory
    from axon.models import Membership, Organization
    primary = Organization.objects.get(slug="nomad-lab")
    other = Organization.objects.get(slug="research-empty")
    actor = Membership.objects.get(tenant=primary, role="admin")
    hold_id = None
    rows = []
    with connection.cursor() as cur:
        cur.execute("SELECT current_user, current_setting('server_version')")
        db_user, version = cur.fetchone()
    if db_user != "axon_runtime":
        raise RuntimeError("The benchmark must measure the restricted runtime role")
    for i,stage in enumerate(STAGES):
        batch = [c for c in suite if c["stage"] == stage]
        if not batch:
            continue
        before = EPOCH + timedelta(minutes=2*i)
        after = before + timedelta(seconds=60)
        cache = {}
        def tenant_for(c):
            return other if c.get("tenant") == "other" else primary
        def key(tenant,args):
            return (str(tenant.pk), tuple(sorted(args.items())))
        def real_tool(tenant, **args):
            # This is the application lookup, scoped like a guest request.
            with scope(tenant):
                return inventory.lookup(tenant, **args)
        # Build a cache of genuine answers *before* the change. All policies see the
        # same text. No fixtures are filled from the labelled expected results.
        with patch.object(djtz, "now", return_value=before):
            for c in batch:
                tenant = tenant_for(c)
                def capture(**args):
                    result = real_tool(tenant, **args)
                    cache[key(tenant,args)] = copy.deepcopy(result)
                    return result
                play(c, before, capture, "snapshot")
        with patch.object(djtz, "now", return_value=after):
            if stage == "blocked":
                with scope(primary):
                    out = inventory.change(primary, actor, {"action":"hold", "arrival":"2027-01-13",
                       "departure":"2027-01-16", "guests":2, "category":"comfort", "request_id":REQUEST_KEY})
                hold_id = out["hold"]["id"]
            elif stage == "released":
                if not hold_id:
                    raise RuntimeError("Missing local hold")
                with scope(primary):
                    inventory.change(primary, actor, {"action":"cancel", "hold_id":str(hold_id)})
            for j,c in enumerate(batch):
                tenant = tenant_for(c)
                def cached(**args):
                    return copy.deepcopy(cache[key(tenant,args)])
                def fresh(**args):
                    return real_tool(tenant, **args)
                obs = {}
                arms = ARMS[j%3:] + ARMS[:j%3]
                for rep in range(repeats+1):
                    # Rotate order; the first pass for each arm/case is a warm-up.
                    for arm in arms[rep%3:] + arms[:rep%3]:
                        start = perf_counter_ns()
                        result = play(c, after, cached if arm == "snapshot" else fresh, arm)
                        dt = (perf_counter_ns()-start)/1e6
                        if rep == 0:
                            obs[arm] = {**result,"id":c["id"],"stage":stage,"family":c["family"],
                                        "expected":c["expected"],"arm":arm,"samples_ms":[]}
                        else:
                            if any(obs[arm][k] != v for k,v in result.items()):
                                raise RuntimeError(f"Non-deterministic decision: {c['id']}/{arm}")
                            obs[arm]["samples_ms"].append(round(dt,4))
                rows.extend(obs[a] for a in ARMS)
    return version, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probes", action="store_true", help="Separate exploratory free-form language diagnostics, not the primary benchmark.")
    parser.add_argument("--repeats", type=int, default=5, choices=range(1,31), metavar="1..30")
    parser.add_argument("--output", type=Path, help="Write full JSON including every case and timings.")
    parser.add_argument("--strict", action="store_true", help="Nonzero exit if any live case is wrong or ungrounded.")
    opt = parser.parse_args()
    suite = cases(opt.probes)
    input_name="language-probes.json" if opt.probes else "cases.json"
    from tools import local
    # Ignore inherited database credentials. tools.local.cluster passes only its own
    # loopback DB settings. Do not read .env.stand or start bot/model transports.
    for k in list(os.environ):
        if k.upper().startswith("PG"):
            del os.environ[k]
    bindir = local.WIN_BIN if os.name == "nt" and local.WIN_BIN.is_dir() else None
    with local.cluster(bindir) as owner:
        owner.pop("LAB_EXPERIMENT",None)
        owner["LAB_NO_INTEGRATIONS"]="1"
        prepare(owner)
        try:
            version, rows = run(suite, opt.repeats)
        finally:
            from django.db import connections
            connections.close_all()
    summary = {a:metrics([r for r in rows if r["arm"]==a]) for a in ARMS}
    report = {"schema":1,"suite":input_name,"suite_sha256":hashlib.sha256((HERE/input_name).read_bytes()).hexdigest(),
              "canonical_with_bindings_sha256":hashlib.sha256(json.dumps(suite,sort_keys=True,ensure_ascii=False,
                       separators=(",",":")).encode("utf-8")).hexdigest(),
              "fixture_day":str(DAY),"measured_utc":datetime.now(timezone.utc).isoformat(),
              "runtime":{"python":platform.python_version(),"postgresql":version},
              "scope":"disposable local PostgreSQL and deterministic policy; no PMS, live LLM or network",
              "warmups_per_arm_case":1,"measured_repetitions_per_arm_case":opt.repeats,
              "summary":summary,"observations":rows}
    if opt.output:
        opt.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    for arm,s in summary.items():
        print(f"{arm}: correct={s['accuracy']['n']}/{s['cases']}; false vacancy="
              f"{s['unsafe_positive']['n']}/{s['unsafe_positive']['d']}; coverage={s['coverage']['n']}/{s['cases']}; "
              f"median={s['latency_ms']['median']}ms; mismatches={s['mismatches']}")
    s=summary["live_local"]
    if opt.strict and (s["mismatches"] or s["binding_mismatches"] or s["evidence_errors"] or s["premature_definites"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
