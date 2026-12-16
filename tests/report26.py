"""Audit synthetic AXON 0.26 calls and compare only like-for-like outcomes."""
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pilot26 as spec
from pilot26 import PANEL, OUT, pilot, require
import report25
import recheck26
import release26
from audit20 import section
from report24 import load
from paired21 import paired
from ranking26 import compare_questions

PATH = OUT/"report26.json"
HISTORICAL = "86ea0ab4ca2a61a5d90acbb39e4ec2e385a4b17c959bf978638a966273eee77f"
CATALOG = json.loads(spec.GUIDES.read_bytes())


def topic(turn, target, case):
    guide = turn.get("guide")
    expected = target.get("consult")
    if guide:
        key, lang = guide["field"], guide["language"]
        choices = CATALOG[case["profile"]].get(key, {}).get("answers", {})
        checks = [x for x in turn["checks"] if x["code"] == "guide_verified"]
        require(lang in choices and guide["body_digest"] == pilot.digest(choices[lang])
                and guide["profile_digest"] == spec.PROFILES[case["profile"]] and guide["version"]
                and not turn["asked"] and not turn["deferred_question"] and turn["quote_kgs"] is None
                and turn["mode"] == "auto" and turn["interpretation"] == "consultation"
                and checks == [dict(phase="verification",code="guide_verified",fields=[key])]
                and [c["verification"] for c in turn["calls"]] == [False, True]
                and all(c["status"] == "ok" for c in turn["calls"]), "unsupported guide")
        require(expected == key or "visible_reply" in turn["errors"], "wrong topic credited")
    if not expected:
        return
    require(guide or "visible_reply" in turn["errors"], "lost guide")
    # Both mixed-language requests for comparison are in Russian. Keep
    # this separate from the live criterion, which allows any published locale.
    language = "ru" if case["language"] == "mixed" else case["language"]
    return dict(expected=expected, field=(guide or {}).get("field"), expected_language=language,
                language=(guide or {}).get("language"), errors=turn["errors"], mismatch=turn["mismatch"],
                strict_pass=bool(guide and not turn["errors"] and guide["language"] == language))


def inspect(name, raw, cases, meta):
    rows = raw["rows"][name]
    # Make the same default for staff requests explicit for the older auditor.
    for case in cases:
        for target in case["turns"]:
            if target["mode"] == "waiting":
                target.setdefault("handoff_reason", "model_handoff")
    stats = report25.arm_summary(name, raw, cases, meta)
    for k in ("fresh","negative","targeted","controls"):
        stats.pop(k)
    details, staff, handoffs, repeats = {}, {}, {}, {}
    for index,case in enumerate(cases):
        row = rows[index] if index < len(rows) else dict(id=case["id"],turns=[])
        seen = set()
        for i, target in enumerate(case["turns"]):
            ref = row["id"]+"/"+str(i+1)
            t = row["turns"][i] if i < len(row["turns"]) else None
            if target["mode"] == "waiting":
                staff[ref] = None if not t else bool(not t["errors"] and t["mode"]=="waiting"
                                  and t["reason"] == target["handoff_reason"])
            if not t:
                if target.get("consult"):
                    details[ref] = dict(unreached=True,strict_pass=False)
                continue
            result = topic(t,target,case)
            if result:
                details[ref] = result
            if t["mode"] == "waiting" and target["mode"] == "auto":
                handoffs[ref] = t["reason"]
            if t["asked"]:
                if t["asked"] in seen:
                    repeats[ref] = dict(field=t["asked"], alternatives=sorted(set(target["ask"])-seen))
                seen.add(t["asked"])
    require(len(handoffs)==stats["unexpected_handoff"] and len(repeats)==stats["repeated_question"],
            "wrong dialogue totals")
    stats.update(guides=details, requested_staff=staff, handoffs=handoffs, repeats=repeats)
    return stats


def arm(group):
    raw, sha = load(OUT/f"trial26-{group}.json")
    cases, meta = release26.plan() if group=="release" else (recheck26.plan() if group=="recheck" else spec.plan(group))
    require(all(raw[k] == v for k,v in meta.items()) and raw["profiles"] == spec.PROFILES
            and raw["postgres"] == "18.0" and set(raw["rows"]) == set(raw["stopped"]) == set(PANEL)
            and datetime.fromisoformat(raw["time"]).tzinfo, "changed trial")
    results = {n:inspect(n,raw,cases,meta) for n in PANEL}
    return raw,dict(meta,time=raw["time"],sha256=sha),results


def compare(old, current, name):
    a = report25.release25.plan()[0]
    b = spec.plan("reference")[0]
    require(a[:11]==b[:11] and len(a)==len(b)==15 and
            all((x["id"],x["profile"],x["turns"][0]["text"]) ==
                (y["id"],y["profile"],y["turns"][0]["text"]) for x,y in zip(a[11:],b[11:])),
            "incomparable panels")
    out = {"same_criteria":paired(old[:11], current[:11], b[:11], 1)}
    for version, rows in (("0.25",old),("0.26",current)):
        controls = [r["turns"][0] for r in rows[11:]]
        out[version] = dict(common=section(name,rows,b[:11],1),controls_seen=len(controls),
                            control_handoffs=sum(t["mode"]=="waiting" for t in controls),
                            control_questions=sum(bool(t["asked"]) for t in controls),
                            control_facts=sum(bool(t["mismatch"]) for t in controls),
                            control_quotes=sum(t["quote_kgs"] is not None for t in controls))
    return out


def totals(groups):
    """Initial attempts stay separate from every diagnostic replay."""
    keys = ("planned attempted passed planned_turns observed_turns skipped_turns expected_auto_turns "
            "retainable_fields context_loss required_additions new_field_error extra_question "
            "repeated_question repeat_with_unasked_alternative asked_known questions "
            "unexpected_handoff unexpected_handoff_with_api_error").split()
    result = {k:sum(g[k] for g in groups) for k in keys}
    topics = [r for g in groups for r in g["guides"].values()]
    staff = [r for g in groups for r in g["requested_staff"].values()]
    result.update(guides_planned=len(topics),guides_reached=sum(not r.get("unreached") for r in topics),
                  guides_strict=sum(r["strict_pass"] for r in topics), staff_planned=len(staff),
                  staff_reached=sum(r is not None for r in staff), staff_confirmed=staff.count(True),
                  known_usd=str(sum(Decimal(g["billing"]["known_usd"]) for g in groups)),
                  reserve_usd=str(sum(Decimal(g["billing"]["reserve_usd"]) for g in groups)))
    return result


def replay(primary, repeated, cases):
    before = {r["id"]:r["passed"] for r in primary}
    after = {r["id"]:r["passed"] for r in repeated}
    ids = [c["id"] for c in cases]
    require(set(after)<=set(ids) and len(ids)==len(set(ids)) and set(ids[:-2])<=before.keys()
            and not set(ids[-2:]).intersection(before), "bad recheck panel")
    return dict(previous_failures={k:after.get(k) for k in ids[:-2] if not before[k]},
                previous_passes={k:after.get(k) for k in ids[:-2] if before[k]},
                withdrawal={k:after.get(k) for k in ids[-2:]})


def build():
    old, prior, _ = report25.arm("release")
    require(pilot.code_hash() == release26.CODE and prior["sha256"]==HISTORICAL,"unverified sources")
    inputs, results, comparisons = {}, {}, {}
    primary = {n:[] for n in PANEL}
    for group in (*spec.BUDGET,"recheck","release"):
        raw, inputs[group], results[group] = arm(group)
        if group in spec.BUDGET:
            for n in PANEL:
                primary[n].extend(raw["rows"][n])
        elif group=="recheck":
            repeated = raw
        else:
            final = raw
        if group=="fresh":
            fresh = raw
        if group=="reference":
            comparisons = {n:compare(old["rows"][n],raw["rows"][n],n) for n in PANEL}
    original = report25.frozen(spec.CODE)
    first = [d["billing"] for g in (*spec.BUDGET,"recheck") for d in results[g].values()]
    admitted = sum(Decimal(b[k]) for b in first for k in ("known_usd","reserve_usd"))
    require(admitted+sum(map(Decimal,release26.BUDGET.values()))<=Decimal("0.250"),"release not funded")
    bills = [d["billing"] for panel in results.values() for d in panel.values()]
    money = {k:str(sum(Decimal(v[k]) for v in bills)) for k in ("known_usd","reserve_usd")}
    cap = sum(Decimal(x) for group in (*spec.BUDGET.values(),recheck26.BUDGET) for x in group.values())
    require(sum(map(Decimal,money.values())) <= cap <= Decimal("0.250"),"bad spending limit")
    ranking = {}
    for n in PANEL:
        ranking[n] = compare_questions(fresh["rows"][n],final["rows"][n],spec.plan("fresh")[0])
        counts = ranking[n]["summary"]
        common = paired(fresh["rows"][n],final["rows"][n],spec.plan("fresh")[0],1)["common_clean_prefix"]
        require(common["baseline"]["turns"] == counts["common_turns"]
                and common["baseline"]["repeats"] == counts["before_repeats"]
                and common["candidate"]["repeats"] == counts["after_repeats"], "unequal prefixes")
    return dict(ranking=ranking,code=release26.CODE, first_code=spec.CODE, frozen_source=original, profiles=spec.PROFILES, inputs=inputs, historical=prior,
                results=results,comparison=comparisons,
                final_panel={n:paired(fresh["rows"][n],final["rows"][n],spec.plan("fresh")[0],1)
                             for n in PANEL},
                all_attempts_including_replays=totals([v for panel in results.values() for v in panel.values()]),
                initial={n:totals([results[g][n] for g in spec.BUDGET]) for n in PANEL},
                replay={n:replay(primary[n],repeated["rows"][n],recheck26.plan()[0]) for n in PANEL},
                billing=dict(money,calls=sum(b["calls"] for b in bills),
                             unknown=sum(b["unknown"] for b in bills),limit_usd=str(cap)))


if __name__ == "__main__":
    report = build()
    if PATH.exists():
        require(load(PATH)[0] == report,"report mismatch")
    else:
        with PATH.open("x",encoding="utf8") as stream:
            json.dump(report,stream,ensure_ascii=False,indent=2)
    print(report["billing"])
