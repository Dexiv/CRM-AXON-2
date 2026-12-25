"""Offline acceptance of a published age-specific tariff through the guest and staff APIs."""
import json
import os
from unittest.mock import patch
from stage49 import base, cases, pilot, plan, PROFILES, publish, require, script, OUT
import transfer49


def family(admin):
    endpoint=pilot.BASE+"/profiles/hotel"
    profile=admin.get(endpoint).json()
    cfg=profile["config"]
    cfg["catalog"]["family-test"]=dict(cfg["catalog"]["rate-a"], child_age_bands=[[0, 10]],
        terms="За номер за ночь для двух взрослых и одного ребёнка", nightly="6700.00")
    cfg["policy"]["regular_rates"].append("family-test")
    cfg["assistant"]["questions"]["children_ages"]="Подскажите, пожалуйста, сколько лет ребёнку?"
    saved=admin.post(endpoint,json.dumps(dict(action="save",revision=profile["revision"],config=cfg)),content_type="application/json")
    require(saved.status_code==200,str(saved.json().get("detail",saved.status_code)))
    pilot.post(admin,endpoint,dict(action="publish",revision=profile["revision"]+1))
    require(admin.get(endpoint).json()["config"]==cfg,"published")
    c=cases()[-1]
    steps=[dict(text=s["text"],script=s["script"]) for _,s in script(c)]
    steps[-1]["facts"]=dict(c["turns"][-1]["facts"],children_ages="6")
    log=[]
    post=pilot.post
    def record(client,url,payload):
        answer=post(client,url,payload)
        if payload.get("text"):
            log.append(dict(text=payload["text"],reply=answer["reply"]))
            if len(log)==1:
                require(not answer.get("offer") and answer["reply"]==cfg["assistant"]["questions"]["children_ages"],"age only")
            else:
                offer=answer["offer"]
                require(offer["rate_id"]=="family-test" and float(offer["total"])==13400 and
                        "один ребёнок (6 лет)" in answer["reply"] and "13 400 KGS" in answer["reply"],"family quote")
        return answer
    with patch.object(pilot,"post",new=record):
        row=transfer49.run(admin,dict(c,rate="family-test",turns=steps))
    require(len(log)==2,"history")
    return dict(profile=pilot.digest(cfg),turns=log,queue=row)


def run():
    with pilot.database() as (admin,_,postgres):
        require(publish(admin)==PROFILES,"profiles")
        clock=pilot.DialogueClock()
        with patch("django.utils.timezone.now",new=clock),patch.dict(
                os.environ,AXON_OPENAI_MODEL="offline",AXON_OPENAI_API_KEY="offline"):
            clock.advance(86400)
            standard=[transfer49.run(admin,c) for c in cases()[:2]]
            result=family(admin)
    with patch.multiple(base,items=cases,PROFILES=PROFILES):
        return dict(code=plan()["code"],standard=standard,family=result,script=pilot.file_hash(OUT.parent.parent/"tests"/"family49.py"))


if __name__=="__main__":
    import sys
    require(sys.argv[1:] in ([],["--save"]),"arguments")
    result=run()
    print(json.dumps(result["family"],ensure_ascii=False))
    target=OUT/"family49.json"
    if sys.argv[1:]:
        with target.open("x",encoding="utf8") as stream:
            json.dump(result,stream,ensure_ascii=False,indent=2)
    else:
        require(json.loads(target.read_bytes())==result,"replay")
