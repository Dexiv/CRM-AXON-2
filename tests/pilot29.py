"""AXON 0.29. Independent synthetic cases and selected regressions scored separately."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
import sys
from unittest.mock import patch

from pilot28 import (BANKS, FOLDER, GUIDES, GUIDE_HASH, MODELS, OUT, PANEL, PROFILES,
                     Observed, cases, credentials, measure, pilot, publish, require, write_new)
from metrics28 import summarize
from report28 import audit, frozen

TRIAL = OUT/"trial29.json"
LOCK = OUT/"plan29.json"
SUMMARY = OUT/"report29.json"
BUDGET = {"openai": "0.045", "anthropic": "0.065"}
REPEAT = ("hotel_28_b", "hotel_28_e", "apparel_28_b", "hotel_28_return", "sport_28_staff")
QUESTIONS = {"category": "Что указать в поле «Категория»? Варианты — Twin, Double, Family."}


def reference(bank):
    # Offline transport fixtures. None are used to generate the real prompts.
    evidence = [
        ["один номер", "Twin", "двух взрослых"], [], ["Балдарды алып барбайбыз"],
        ["2027-08-27", "2027-08-30"],
        ["2027-07-16", "2027-07-18"], ["Два взрослых", "без детей", "один номер", "Twin"],
        ["2027-07-14"], ["Нас двое", "йогу"], [], ["абонементу"],
        ["всего три участника"], [], [],
    ]
    source = iter(evidence)
    for case in bank:
        previous = {}
        for t in case["turns"]:
            additions = [(k, v) for k, v in t["facts"].items() if previous.get(k) != v]
            changes = [dict(field=k, value=str(v), evidence=q)
                       for (k, v), q in zip(additions, next(source), strict=True)]
            intent = "consult" if t.get("consult") else "handoff" if t["mode"] == "waiting" else "update"
            ref = t["consult"]+"@"+t["locale"] if t.get("consult") else ""
            t["script"] = dict(intent=intent, changes=changes, ask=ref)
            previous = t["facts"]
    require(next(source, None) is None, "reference drift")


def suite(offline=False):
    fresh = json.loads((FOLDER/"fresh29.json").read_bytes())
    require(len(fresh) == 4, "unexpected holdout")
    if offline:
        reference(fresh)
    previous = {c["id"]: c for c in cases(offline)}
    bank = fresh + [previous[k] for k in REPEAT]
    require(len({c["id"] for c in bank}) == len(bank), "duplicate case")
    for c in bank:
        for t in c["turns"]:
            require(("script" in t) == offline, "script mismatch")
            pilot.openai_provider._public_text(t["text"])
            if t.get("quote_kgs"):
                t["offer_check"] = tuple(t["offer_check"])
    return bank


def plan():
    bank = suite()
    require(pilot.file_hash(GUIDES) == GUIDE_HASH and
            {n:pilot.RATES[n][0] for n in PANEL} == MODELS, "provider or profile drift")
    return dict(code=pilot.code_hash(), cases=pilot.digest(bank), ids=[c["id"] for c in bank],
                clock=pilot.START.isoformat(), profiles=PROFILES, guides=GUIDE_HASH, models=MODELS,
                scripts={f:pilot.file_hash(FOLDER/f) for f in
                         (*BANKS,"fresh29.json","pilot23.py","pilot26.py","pilot28.py","metrics28.py",
                          "report23.py","report28.py","pilot29.py")},
                rates={n:list(pilot.RATES[n]) for n in PANEL}, budget=BUDGET, allowance=2,
                max_calls=3*sum(len(c["turns"]) for c in bank))


def report():
    meta = json.loads(LOCK.read_bytes())
    require(meta == dict(plan(),code=meta["code"]), "criteria drift")
    source = frozen(meta["code"])
    record = json.loads(TRIAL.read_bytes())
    require(all(record[k] == v for k,v in meta.items()) and record["mode"] == "live"
            and record["state"] in ("complete","stopped"), "unexpected record")
    bank = suite()
    require(pilot.digest(bank) == meta["cases"], "changed suite")
    results, diagnostics = {}, {}
    for n in PANEL:
        rows = record["rows"][n]
        require(len(rows) == len(bank) or record["stopped"][n], "missing dialogues")
        checked = audit(n,meta,rows,bank)
        diagnostics[n] = {k:checked[k] for k in
                          ("failures","repeated_fields","long_return","unexpected_causes","billing")}
        results[n] = {group:summarize(n,bank[part],rows[part])
                      for group,part in (("new",slice(4)),("repeat",slice(4,None)))}
    return dict(code=meta["code"], source=source, trial=pilot.file_hash(TRIAL),
                results=results, diagnostics=diagnostics)


def run(mode):
    live = mode == "--live"
    bank, meta = suite(not live), plan()
    if live:
        require(not any(p.exists() for p in (TRIAL,TRIAL.with_suffix(".tmp"),SUMMARY))
                and json.loads(LOCK.read_bytes()) == meta, "changed or used plan")
        frozen(meta["code"])
        keys = credentials()
        write_new(TRIAL,dict(meta,state="started"))
    else:
        keys = dict.fromkeys(PANEL,"offline")
    meters = {n:Observed(n,keys[n],live=live,max_calls=meta["max_calls"],budget=Decimal(BUDGET[n]))
              for n in PANEL}
    for meter in meters.values():
        meter.timeout_allowance = meta["allowance"]
    rows = {n:[] for n in PANEL}
    with patch.dict(pilot.pilot_expectations.QUESTIONS,QUESTIONS), pilot.database() as (admin,profiles,postgres):
        require(profiles == pilot.APPROVED_PROFILES and publish(admin) == PROFILES, "profile drift")
        for i,c in enumerate(bank):
            for n in pilot.provider_order(meters,i,0,"trial20"):
                m = meters[n]
                if m.stop:
                    continue
                row = measure(c,admin,m)
                rows[n].append(row)
                print(n,c["id"],row["passed"],len(row["turns"]),len(m.calls),m.spent,m.stop,flush=True)
                if live:
                    record = dict(meta, mode="live", state="partial", postgres=postgres, rows=rows,
                                  stopped={k:x.stop for k,x in meters.items()},
                                  time=datetime.now(timezone.utc).isoformat())
                    tmp = TRIAL.with_suffix(".tmp")
                    write_new(tmp,record)
                    os.replace(tmp,TRIAL)
                elif not row["passed"]:
                    print([(t["step"],t["errors"],t["checks"]) for t in row["turns"] if t["errors"]])
                require(m.stop != "side_effect","unexpected operation")
    require(plan() == meta,"inputs changed")
    if live:
        record["state"] = "stopped" if any(record["stopped"].values()) else "complete"
        write_new(tmp,record)
        os.replace(tmp,TRIAL)
        write_new(SUMMARY,report())
    else:
        require(all(len(rs) == len(bank) and all(r["passed"] for r in rs) for rs in rows.values()),
                "reference failed")
        if mode == "--freeze":
            from zipfile import ZipFile, ZIP_DEFLATED
            root = FOLDER.parent
            archive = OUT/("sources-"+meta["code"][:12]+".zip")
            if not archive.exists():
                paths = [root/"manage.py", root/"requirements.txt"]
                for module in ("architecture","axon","tools"):
                    paths.extend((root/module).rglob("*.py"))
                with ZipFile(archive,"x",ZIP_DEFLATED) as z:
                    for path in sorted(paths):
                        z.write(path,path.relative_to(root))
            frozen(meta["code"])
            write_new(LOCK,meta)


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--freeze"],["--live"],["--report"]), "unexpected options")
    if "--report" in sys.argv:
        if SUMMARY.exists():
            require(report() == json.loads(SUMMARY.read_bytes()), "report drift")
        else:
            write_new(SUMMARY,report())
    else:
        run(sys.argv[1] if len(sys.argv)>1 else "")
