"""A 46-event HTTP/DB soak. Offline only. Does not measure language understanding."""
import json
from unittest.mock import patch

from final46 import original,base,pilot,require,PROFILES,publish,exercise,check,OUT,script
import final46

RECORD=OUT/"memory46.json"


initial_cases=final46.cases


def cases():
    tail=initial_cases()[0]
    follow=tail["follow"]
    terms=original.ask("А что входит по этому тарифу?","consult","terms:1","ru")
    # Simulate repeated comparisons over several hours, alternating reference
    # checks, previews and reads. Every event also goes through idempotent replay.
    extra=[]
    for index in range(9):
        extra.extend([
            ("question",dict(terms,delay=300)),
            ("question",dict(follow[1][1],delay=300)),
            ("edit",dict(follow[3][1],text=f"Можно продлить заявку №{990+index}?",delay=300)),
            ("question",dict(follow[2][1],delay=300)),
        ])
    row=dict(tail,id="hotel_46_soak",follow=follow[:1]+extra+follow[1:])
    require(len(script(row))==46,"count")
    return [row]


def plan():
    data=original.plan()
    data.update(max_calls=128,protocol="Offline only. Repeated read, preview, unrelated reference and recovery.")
    for name in ("final46.py","memory46.py"):
        data["scripts"][name]=pilot.file_hash(final46.FOLDER/name)
    return data


def grade(record,meta,live):
    require(not live,"offline only")
    with patch.object(final46,"cases",cases):
        scores=check(record,meta,False)
    require(all(item["passed"]==1 for item in scores.values()),"soak")
    return scores


if __name__=="__main__":
    import sys
    require(sys.argv[1:] in ([],["--freeze"]),"offline only")
    with patch.multiple(base,items=cases,PROFILES=PROFILES,publish=publish,plan=plan,check=grade,
            exercise=exercise,PLAN=OUT/"memoryPlan46.json",OFFLINE=RECORD):
        if sys.argv[1:]:
            factory=pilot.Meter
            def offline(provider,*args,**kwargs):
                require(not kwargs["live"],"offline")
                return factory(provider,*args,output_cap=final46.CAPS[provider],**kwargs)
            with patch.object(pilot,"Meter",offline):
                base.run("--freeze")
        else:
            meta=plan()
            require(meta==json.loads(base.PLAN.read_bytes()),"memory plan")
            print(grade(json.loads(RECORD.read_bytes()),meta,False))
