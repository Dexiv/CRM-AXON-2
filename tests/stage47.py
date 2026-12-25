"""Paired regression of the original 14-step path and independent contrasts."""
import json
import sys
from unittest.mock import patch
import final46
from final46 import base, original, pilot, require, OUT, FOLDER, PROFILES, publish, CAPS, script
from contrast47 import extra_cases

PLAN,OFFLINE,TRIAL=[OUT/(s+"47.json") for s in ("validatedPlan","validatedOffline","trial")]


def cases():
    journey=final46.original_cases()[0]
    journey["turns"][0]["missing"]=["check_out"]
    tail,_,week,_=final46.cases()
    # Insert an unrelated fact between the proposed period and a bare weekday.
    first,last=week["turns"]
    adults=original.intake("Да, и ещё момент, нас двое взрослых.",
             dict(category="Twin",adults=2),["check_in","check_out","rooms","children_ages"],
             ("adults","нас двое взрослых"),delay=300)
    interleaved=dict(week,id="hotel_47_interrupted",turns=[first,dict(adults,must=[]),
              dict(last,missing=["rooms","children_ages"],facts=dict(last["facts"],adults=2))])
    return [journey,tail,interleaved,*extra_cases()]


def plan():
    meta=original.plan()
    meta.update(max_calls=81,protocol="Unchanged 14 and 10 event scripts, interrupted date selection and two new cross-domain cases.",
                sequences=pilot.digest([script(case) for case in cases()]))
    for name in ("final46.py","repeat46.py","report46.py","contrast47.py","stage47.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


def grade(case,step,spec):
    from axon.core.validation_trace import codes_only
    if any(c["status"]!="ok" for c in step["calls"]):
        return "transport"
    if step["step"] in ("edit","question"):
        # Never persist free-form model text or internal identifiers here.
        if step.get("checks")!=codes_only(step.get("checks",[])):
            return "diagnostics"
    if step["step"]=="intake" and case["profile"]=="hotel":
        if spec["missing"] and step["reply"].count("?")!=1 and step["mode"]=="auto":
            return "question count"
        if case["id"]=="hotel_47_switch" and spec is not case["turns"][0] and any(
                s in step["reply"] for s in ("19.12.2026","20.12.2026")):
            return "stale window"
    err=final46.grade(case,step,spec)
    return err.removeprefix("step 1: ") if err else None


def exercise(case,admin,meter,row):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    from axon.core.validation_trace import codes_only
    post=pilot.post
    event=None

    def send(client,url,body):
        nonlocal event
        event=body.get("event_id")
        return post(client,url,body)

    def capture(c,step,spec):
        if step["step"] in ("question","edit"):
            with transaction.atomic():
                data=Audit.objects.get(tenant=scope("nomad-lab"),topic="intent.read",payload__event=event).payload
            step["checks"]=codes_only(data["checks"])
        return grade(c,step,spec)

    with patch.object(pilot,"post",send),patch.multiple(original,script=script,grade=capture):
        return original.exercise(case,admin,meter,row)


def check(record,meta,live):
    with patch.multiple(original,cases=cases,script=script,grade=grade):
        return original.check(record,meta,live)


def run(mode):
    factory=pilot.Meter
    def meter(provider,*args,**kwargs):
        return factory(provider,*args,output_cap=CAPS[provider],**kwargs)
    with patch.object(pilot,"Meter",meter),patch.multiple(base,items=cases,PROFILES=PROFILES,publish=publish,plan=plan,check=check,
            exercise=exercise,PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")
