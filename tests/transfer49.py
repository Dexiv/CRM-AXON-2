"""Two HTTP request receipts checked against the sales queue. Offline only."""
import json
import os
from unittest.mock import patch
from stage49 import pilot, base, CONTACT, PROFILES, publish, require, cases, submission


def run(admin,case):
    from django.test import Client
    from axon.test_api import command
    guest=Client(HTTP_HOST="localhost")
    opened=pilot.post(guest,pilot.BASE+"/chats",{"profile":case["profile"]})
    token=opened["token"]
    guest.defaults["HTTP_X_CHAT_TOKEN"]=token
    url=pilot.BASE+"/chats/"+opened["id"]
    key=opened["case_id"]
    def queue():
        result=admin.get(pilot.BASE+"/cases?stage=requested").json()
        return [c for c in result["cases"] if c["id"]==key]
    def respond(body,placeholder):
        wire=json.loads(body)
        packet=json.loads(wire["input"])
        require(packet["text"]==turn["text"] and not wire["store"],"wire")
        require(all(v.encode() not in body for v in (token,key,CONTACT)),"private")
        return base.envelope(turn["script"],{})
    for turn in case["turns"]:
        with patch.object(pilot.openai_provider,"_post",new=respond):
            response=pilot.post(guest,url,command("message",text=turn["text"]))
        require(not queue(),"premature transfer")
    offer=response["offer"]
    require(offer["simulation"] and offer["rate_id"]==case["rate"],"source")
    event=command("accept",case_id=key,offer_id=offer["id"],fields={"contact":CONTACT})
    answer=pilot.post(guest,url,event)
    require(pilot.post(guest,url,event)["duplicate"],"duplicate")
    proof=submission(key,key,offer["id"],event["event_id"],case["turns"][-1]["facts"],1)
    require(proof["consent"] and proof["receipt"] and proof["operation"]=="request","consent")
    row,=queue()
    require(row["chat_id"]==opened["id"] and row["stage"]=="requested","queue")
    staff=admin.get(url).json()
    require(staff["contacts"]=={"contact":CONTACT} and staff["contact_source"]=="case","own contact")
    receipt=admin.get(f"{pilot.BASE}/cases/{key}/confirmation").json()
    require(receipt["submitted"] and receipt["simulation"] and not receipt["operations"]
            and receipt["offer_id"]==offer["id"],"reservation must not be confirmed")
    require("№" not in answer["reply"] and CONTACT not in answer["reply"] and "пока нет" in answer["reply"],
            "confirmation wording")
    if case["profile"]=="hotel":
        require("отдел продаж" in answer["reply"] and "предоплат" in answer["reply"],"sales followup")
    else:
        require("предоплат" not in answer["reply"] and "бронирован" not in answer["reply"],"profile separation")
    return dict(profile=case["profile"],stage=row["stage"],simulated=True,receipt=answer["reply"],
                visible_to_sales=True,confirmed=False,receipt_count=1)


if __name__=="__main__":
    with pilot.database() as (admin,_,postgres):
        require(publish(admin)==PROFILES,"profiles")
        clock=pilot.DialogueClock()
        with patch("django.utils.timezone.now",new=clock),patch.dict(
                os.environ,AXON_OPENAI_MODEL="offline",AXON_OPENAI_API_KEY="offline"):
            clock.advance(86400)
            print(json.dumps([run(admin,c) for c in cases()[:2]],ensure_ascii=False))
