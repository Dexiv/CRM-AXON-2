"""AXON 0.26. One immutable panel per process. Rehearse without credentials by default."""
from datetime import datetime, timezone
from decimal import Decimal
from getpass import getpass, GetPassWarning
import json
from pathlib import Path
import sys
import warnings


from copy import deepcopy
import pilot25
import bank26
import pilot24
from pilot25 import OUT, PANEL, ROOT, require
from pilot24 import measure, pilot

CODE = "d5169dd86bbddb7e394372a08b3e968d71b74187840f36d892ecc13c4e2f5cac"
GUIDES = ROOT/"axon/examples/guides26.json"
GUIDE_HASH = "9d26fb25dccc25b09b24163e4e978c02d602989ccc5d5571ce6175cc2871b655"
PROFILES = {
    "apparel": "ec56bdebe8a700bfb4ddf3bc2cb0c47a31a5388a2ce1f66384bc9702be858eee",
    "florist": "e54b8fcdd9f6013309c9f83ec0560cddc6319874a1b5823be868e0d1f28a1b91",
    "hotel": "e4c237feb03c1b0524ed1dc820a3fdea7ac1fb4618ca237da7a877f22a74bc91",
    "sport": "3191f465ef016d6e487d77d4567b9492b392559d6fa45e0b67d845ce848be071"
}
BANK = "b3a577bf8d5cf719123194a53468e382f1f2e55d1013a4419708ee0eb05a76eb"
CASES = {False:"6c8612d23dd7e8003ef3e31ab231f141ce5788c835d1545bb389acf7709c9d38",
         True:"dcb6a79f92efd38cafa63c7c684aa8cbaa63bf7e53f42512e9a3838b39a253d1"}
BUDGET = {"fresh":{"openai":"0.025","anthropic":"0.043"},
          "reference":{"openai":"0.041","anthropic":"0.069"}}



def publish(admin):
    guides = json.loads(GUIDES.read_bytes())
    hashes = dict(pilot.APPROVED_PROFILES)
    for profile,topics in guides.items():
        endpoint = pilot.BASE + "/profiles/" + profile
        data = admin.get(endpoint).json()
        config = data["config"]
        require(pilot.digest(config) == hashes[profile], "different starting profile")
        config["assistant"]["guides"] = topics
        pilot.post(admin,endpoint,dict(action="save",revision=2,config=config))
        pilot.post(admin,endpoint,dict(action="publish",revision=3))
        published = admin.get(endpoint).json()["config"]
        require(published == config, "profile differs")
        hashes[profile] = pilot.digest(published)
    return hashes



def plan(arm, offline=False):
    require(arm in BUDGET and pilot.file_hash(GUIDES) == GUIDE_HASH and
            pilot.file_hash(Path(bank26.__file__)) == BANK, "unverified inputs")
    if arm == "fresh":
        cases = bank26.scripted() if offline else bank26.cases()
        require(pilot.digest(cases) == CASES[offline], "changed cases")
    else:
        cases = deepcopy(pilot25.plan("candidate",offline)[0])
        for case, topic, lang in zip(cases[-4:], ("children_ages","service","category","kind"),
                                     ("ky","en","ru","ru"), strict=True):
            case["language"] = lang
            t = case["turns"][0]
            t.update(consult=topic, ask=[])
            if offline:
                t["script"] = dict(intent="consult", ask=topic+"@"+lang, changes=[])
    for c in cases:
        for t in c["turns"]:
            require(("script" in t) == offline, "mixed inputs")
            pilot.openai_provider._public_text(t["text"])
    return cases, dict(group=arm, mode="offline" if offline else "live", code=CODE,
        script=pilot.file_hash(Path(__file__)), runner=pilot.file_hash(Path(pilot24.__file__)),
        prior_runner=pilot.file_hash(Path(pilot25.__file__)), guides=GUIDE_HASH,
        bank=BANK, cases=pilot.digest(cases), clock=pilot.START.isoformat(), budget=BUDGET[arm],
        allowance=3 if arm=="fresh" else 4, max_calls=3*sum(len(c["turns"]) for c in cases),
        models={n:pilot.RATES[n][0] for n in PANEL})


def run(arm, live):
    root = ROOT
    cases, meta = plan(arm, not live)
    require(pilot.ROOT == root and pilot.code_hash() == meta["code"], "wrong sources")
    target = OUT / ("trial26-" + arm + ".json")
    if live:
        require(not target.exists() and sys.stdin.isatty(), "new run and secure terminal required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            keys = {n:getpass(n + " API key: ") for n in PANEL}
        require(all(keys.values()) and len(set(keys.values())) == 2, "bad keys")
    else:
        keys = dict.fromkeys(PANEL, "offline")
    meters = {n:pilot.Meter(n,k,live=live,max_calls=meta["max_calls"],budget=Decimal(meta["budget"][n]))
              for n,k in keys.items()}
    for m in meters.values():
        m.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}
    with pilot.database() as (admin,profiles,postgres):
        require(profiles == pilot.APPROVED_PROFILES, "changed profile")
        profiles = publish(admin)
        require(profiles == PROFILES, "unverified publication")
        for i, case in enumerate(cases):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                if not meters[n].stop:
                    rows[n].append(measure(case,admin,meters[n]))
                    require(meters[n].stop != "side_effect", "unexpected side effect")
    require(pilot.code_hash() == meta["code"] and plan(arm, not live)[1] == meta, "changed run")
    if live:
        with target.open("x",encoding="utf8") as stream:
            json.dump(dict(meta, profiles=profiles, postgres=postgres, rows=rows,
                stopped={n:m.stop for n,m in meters.items()}, time=datetime.now(timezone.utc).isoformat()),
                stream,ensure_ascii=False,indent=2)
    for n,m in meters.items():
        failed = [r["id"] for r in rows[n] if not r["passed"]]
        print(n,len(rows[n]),len(m.calls),m.spent,m.stop,failed)
        if not live:
            for row in rows[n]:
                if not row["passed"]:
                    print(str(row)[-1900:])
            require(len(rows[n]) == len(cases) and not failed, "rehearsal failed")



if __name__ == "__main__":
    require(sys.argv[1:2] and sys.argv[1] in BUDGET and sys.argv[2:] in ([],["--live"]),
            "usage: pilot26.py fresh|reference [--live]")
    run(sys.argv[1],len(sys.argv)>2)
