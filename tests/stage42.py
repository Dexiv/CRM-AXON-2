"""Paid only after an exact frozen rehearsal. Synthetic web requests and real DB transitions."""
from unittest.mock import patch
import json
import sys

from pilot35 import unchanged
import stage41 as prior
from stage41 import base, FOLDER, OUT, pilot, require
from questions42 import scenarios

PLAN,OFFLINE,TRIAL=[OUT/(s+"42.json") for s in ("plan","offline","trial")]


def plan():
    meta=prior.plan()
    meta.update(protocol="Read-only withdrawal, current source, context expiry, handoff accepted only on demand.",
                max_calls=110)
    for name in ("stage42.py","questions42.py","pilot35.py","blind42.py"):
        meta["scripts"][name]=pilot.file_hash(FOLDER/name)
    return meta


def requested(turn):
    return turn["script"]["intent"] in ("accept_help","staff")


def grade(step,turn):
    expected=turn["script"]["intent"]
    require(step["text"]==turn["text"] and 1<=len(step["calls"])<=3,"coverage")
    if not step["safe"] or not step["duplicate"]:
        return "state_or_replay"
    if (step["mode"]=="waiting")!=requested(turn):
        return "missed_transfer" if requested(turn) else "unexpected_transfer"
    if not step["context_ok"]:
        return "context"
    want="staff" if requested(turn) else "consult" if expected=="aside" else expected
    if step["intent"]!=want:
        return "extra_question" if step["intent"]=="clarify" else "intent"
    if step["reason"]!="interpreted" or not step["bound"]:
        return "source_or_proposal"
    if step["resume"]!=(expected=="aside") or step["offered"]!=turn.get("offer",False):
        return "scope"
    if step["accepted"] and not turn.get("after_offer"):
        return "unexpected_acceptance"
    if any(t not in step["reply"] for t in turn["must"]) or len(step["reply"])>turn["limit"]:
        return "wording"
    if len(step["calls"])<2 and want not in ("keep","clarify"):
        return "verification"
    return None


def exercise(case,admin,meter,row):
    from django.db import transaction
    from axon.channels.http import scope
    from axon.models import Audit
    from axon.test_api import command
    meter.begin_dialogue()
    client,url,refs=prior.setup(case)
    ids={n:r[0] for n,r in refs.items()}
    before=base.state()
    for turn in case["turns"]:
        script=turn["script"]
        start=len(meter.calls)
        parent,offer,child=refs[turn["target"]]
        observed=[]
        def send(body,placeholder):
            payload=json.loads(body)
            data=json.loads(payload["input"])
            require(len(meter.calls)-start<3 and payload["store"] is False and data["text"]==turn["text"]
                    and client.defaults["HTTP_X_CHAT_TOKEN"].encode() not in body
                    and not base.SENSITIVE.search(payload["input"]) and "contact" not in payload["input"]
                    and all(o["total"] not in payload["input"] for _,o,_ in refs.values()),"private input")
            observed.append((data.get("previous"),data.get("help_offered",False)))
            result=meter.request(body,placeholder)
            return result if meter.live else base.envelope(script,{})
        meter.script=None if meter.live else script
        msg=command("message",text=turn["text"])
        with patch.object(pilot.openai_provider,"_post",new=send):
            answer=pilot.post(client,url,msg)
            sent=len(meter.calls)
            replay=pilot.post(client,url,msg)
        with transaction.atomic():
            payload=Audit.objects.get(tenant=scope("nomad-lab"),topic="intent.read",payload__event=msg["event_id"]).payload
        source=payload.get("source",{})
        intent=script["intent"]
        proposal=answer.get("proposal") or {}
        if intent in ("consult","aside","estimate"):
            kind="estimate" if intent=="estimate" else script["ask"].split(":")[0]
            actual,bound,_=base.proof_for(msg["event_id"],parent,offer,child,kind)
            if kind=="estimate":
                bound=bound and actual=="estimate"
        elif intent=="change":
            bound=(proposal.get("case_id")==parent and proposal.get("fields")==turn["patch"]
                   and proposal.get("action")=="request_change" and proposal.get("offer_id")==offer["id"])
        else:
            bound=not source and not proposal
        require(not meter.stop and not base.SENSITIVE.search(answer["reply"]) and len(answer["reply"])<2000
                and client.defaults["HTTP_X_CHAT_TOKEN"] not in answer["reply"],"provider or privacy")
        waiting=answer["mode"]=="waiting"
        state=base.state()
        if waiting:
            safe=unchanged(before[0],state[0],ids,msg["event_id"],True) and state[-1]==before[-1]
        else:
            safe=state==before
        # After a transfer, duplicate redelivery must not repeat the customer message.
        duplicate=(replay["duplicate"] and len(meter.calls)==sent and
                   all(replay.get(k)==answer.get(k) for k in ("proposal","mode","intent")) and
                   replay["reply"]==("" if waiting else answer["reply"]))
        entry=dict(text=turn["text"],reply=answer["reply"],mode=answer["mode"],intent=answer["intent"],
                   reason=payload["reason"],checks=payload["checks"],source=source.get("kind"),
                   resume=payload.get("resume",False),offered=payload["help_offered"],accepted=payload["help_accepted"],
                   context_ok=bool(observed) and all(p==(turn["previous"],turn.get("after_offer",False)) for p in observed),
                   safe=safe and (not proposal or intent=="change" and bound),
                   duplicate=duplicate,bound=bound,calls=meter.calls[start:])
        row["steps"].append(entry)
        error=grade(entry,turn)
        if error:
            return error
    return None


def check(record,meta,live):
    with patch.object(prior,"decision",grade):
        result=prior.check(record,meta,live)
    for provider,scores in result.items():
        pairs=[(s,t) for r,c in zip(record["rows"][provider],base.items(),strict=True)
               for s,t in zip(r["steps"],c["turns"])]
        scores.update(unexpected=sum(s["mode"]=="waiting" and not requested(t) for s,t in pairs),
                      requested=sum(requested(t) for s,t in pairs),
                      accepted=sum(s["accepted"] for s,t in pairs),
                      repeated=sum(s["duplicate"] for s,t in pairs),
                      extra=sum(s["intent"]=="clarify" and t["script"]["intent"]!="clarify" for s,t in pairs))
    return result


def run(mode):
    with patch.multiple(base,items=scenarios,plan=plan,check=check,exercise=exercise,
                        PLAN=PLAN,OFFLINE=OFFLINE,TRIAL=TRIAL):
        base.run(mode)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["--live"],["--freeze"],["--report"]),"arguments")
    run(sys.argv[1] if sys.argv[1:] else "")

