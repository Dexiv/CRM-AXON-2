"""Offline audit of five synthetic 0.24 runs. Keep the 0.23 criterion visible."""
from collections import Counter
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pilot24 import BUDGET, CODE, OUT, PANEL, pilot, plan, require
from audit20 import check_rows, section
from audit22 import metrics, unique, verify_calls, verify_grades
from paired21 import paired
from report21 import matched_availability
from report23 import inspect as inspect23, frozen
import confirm24
import release24

REPORT = OUT / "report24.json"
BASE = {
    "final": "c9fa5b59ee9ab84b32bd2d608bfed979f8c751ce827392b913166151488b38ec",
    "trial20": "7b4d1646b6155b3c6dd69ff14f430341ef1b8787b5026d1d5ceb64ed179618e4",
}
BASE_REPORT = "334ff355f4a37bb2145ffe9e1fbdba22355e78aaa5fad8c1969cd87c3baeb3ab"


def load(path, expected=None):
    raw = path.read_bytes()
    fingerprint = sha256(raw).hexdigest()
    require(not expected or expected == fingerprint, "changed reference")
    return json.loads(raw, object_pairs_hook=unique), fingerprint


def versions(group):
    previous, _ = load(OUT / "report23.json", BASE_REPORT)
    if group in ("new","confirm","release"):
        return previous, None
    key = "final" if group == "repeat" else "trial20"
    data, _ = load(OUT / f"trial23-{key}.json", BASE[key])
    require(data["cases"] == plan(group)[1]["cases"]
            and data["code"] == previous["input"][key]["code"], "incompatible comparison")
    inspect23(data, key, previous)
    return previous, data


def confirmed_hold(t, target, previous, case):
    key = t.get("deferred_question")
    checks = t["checks"]
    require(key and not t["asked"] and t["requested"] == "" and t["verified_supplement"] is True
            and t["question_selection"] == {"default":key, "reason":"no_safe_alternative"}
            and previous and previous["asked"] == key and key in target["ask"]
            and t["mode"] == "auto" and t["quote_kgs"] is None
            and t["interpretation"] == "model_fields" and t["calls"] and t["calls"][-1]["verification"]
            and checks and checks[-1]["code"] == "verified" and checks[-1]["phase"] == "verification",
            "unverified hold")
    profile = json.loads((pilot.ROOT / "architecture/profiles" / (case["profile"] + ".json")).read_bytes())
    remaining = t["remaining_on_hold"]
    require(pilot.complete_missing(profile, target["facts"], remaining)
            and len(remaining) > 1 and key in remaining, "missing fields changed")


def decisions(rows, cases):
    summary = Counter()
    for row, case in zip(rows, cases):
        previous = None
        for t, target in zip(row["turns"], case["turns"]):
            require(type(t["kept_after_supplement"]) is bool and type(t["verified_supplement"]) is bool,
                    "invalid hold marker")
            selection = t["question_selection"]
            if selection:
                require(set(selection) == {"reason","default"} and selection["reason"] in (
                    "no_safe_alternative", "protected", "fresh", "alternative", "keep_binding"),
                    "unknown decision")
                if selection["reason"] in ("alternative","keep_binding"):
                    require(t["asked"] and t["asked"] != selection["default"], "no switch")
                summary[selection["reason"]] += 1
            if t["kept_after_supplement"]:
                confirmed_hold(t, target, previous, case)
                summary["extended_holds"] += 1
            else:
                require(t["remaining_on_hold"] is None, "unexpected hold fields")
                if t.get("deferred_question") and not t["errors"]:
                    profile = json.loads((pilot.ROOT / "architecture/profiles" /
                                          (case["profile"] + ".json")).read_bytes())
                    require(pilot.complete_missing(profile, target["facts"], [t["deferred_question"]]),
                            "ordinary hold has other obligations")
            if previous and previous["asked"] and previous["asked"] == t["asked"]:
                summary["immediate_repeats"] += 1
            previous = t
    return dict(summary)


def voluntary(rows, cases):
    # Only the first four cases have the pre-registered addition at step two.
    observations = {}
    for r,c in zip(rows[:4], cases[:4]):
        first, *rest = r["turns"]
        target = c["turns"][1]
        key = first["asked"]
        eligible = bool(not first["errors"] and key and key in target["ask"]
                        and key not in target["facts"] and rest)
        shot = rest[0] if rest else {}
        if not eligible:
            state = "not_observed"
        elif shot["errors"]:
            state = "error"
        elif shot["deferred_question"] == key:
            state = "held"
        elif shot["asked"] == key:
            state = "repeat"
        else:
            state = "switched"
        observations[c["id"]] = state
    return observations


def selected(group):
    if group == "release":
        return release24.plan()
    return confirm24.plan() if group == "confirm" else plan(group)


def inspect(data, group):
    cases, meta = selected(group)
    base, old = versions(group)
    require(all(data[k] == v for k,v in meta.items()) and data["profiles"] == base["profiles"]
            == pilot.APPROVED_PROFILES and data["postgres"] == base["postgres"]
            and data["clock"] == base["clock"] and set(data["stopped"]) == set(data["rows"]) == set(PANEL)
            and datetime.fromisoformat(data["time"]).tzinfo, "wrong experiment")
    results = {}
    for n in PANEL:
        rows = data["rows"][n]
        stop = data["stopped"][n]
        check_rows(rows, cases, 1, stop, allow_verified_hold=True)
        for row, case in zip(rows,cases):
            verify_grades(row,case)
        turns = [t for r in rows for t in r["turns"]]
        verify_calls(n, turns, stop, Decimal(meta["budget"][n]), meta["max_calls"], allowance=meta["allowance"])
        calls = [c for t in turns for c in t["calls"]]
        require(all((c.get("timeout_scope") in ("socket","turn")) == (c.get("failure_code") == "timeout")
                    for c in calls), "invalid timeout")
        summary = dict(overall=section(n, rows, cases, 1), stopped=stop,
                       complete=not stop and len(cases) == len(rows))
        stats = metrics(summary, rows, cases)
        stats["decisions"] = decisions(rows, cases)
        stats["passed_under_023_rules"] = sum(r["passed"] and not any(t["kept_after_supplement"]
                                                 for t in r["turns"]) for r in rows)
        stats["timeouts"] = dict(Counter(c["timeout_scope"] for c in calls if c.get("timeout_scope")))
        stats["first_failures"] = {r["id"]: next([t["step"], t["errors"], t["mismatch"]]
                               for t in r["turns"] if t["errors"]) for r in rows if not r["passed"]}
        if old:
            prior = old["rows"][n]
            stats["previous_code"] = old["code"]
            stats["previous_passed"] = sum(r["passed"] for r in prior)
            stats["paired"] = paired(prior, rows, cases, 1)
            stats["matched_transport"] = matched_availability(prior, rows)
        else:
            if group != "release":
                stats["additions"] = voluntary(rows, cases)
            if group == "confirm":
                stats["new_only"] = section(n, rows[:8], cases[:8], 1)
                stats["targeted_only"] = section(n, rows[8:], cases[8:], 1)
                initial, _ = load(OUT / "trial24-new.json")
                stats["paired_new"] = paired(initial["rows"][n],rows[:8],cases[:8],1)
                stats["strict_new"] = sum(r["passed"] and not any(t["kept_after_supplement"]
                                            for t in r["turns"]) for r in rows[:8])
        results[n] = stats
    return results


def first_cost():
    amount = Decimal(0)
    for g in BUDGET:
        data, _ = load(OUT / f"trial24-{g}.json")
        for s in inspect(data,g).values():
            require(s["unknown_calls"] == s["reserved_timeouts"], "unreserved expense")
            amount += Decimal(s["known_subtotal_usd"]) + Decimal(s["timeout_reserve_usd"])
    return amount


def prior_cost():
    amount = first_cost()
    require(amount + sum(map(Decimal,confirm24.BUDGET.values())) <= Decimal("0.28"), "insufficient reserve")
    data, _ = load(confirm24.PATH)
    for s in inspect(data, "confirm").values():
        require(s["unknown_calls"] == s["reserved_timeouts"], "unreserved expense")
        amount += Decimal(s["known_subtotal_usd"]) + Decimal(s["timeout_reserve_usd"])
    return amount


def build():
    require(pilot.code_hash() == release24.FINAL, "different release")
    require(prior_cost() + sum(map(Decimal,release24.BUDGET.values())) <= Decimal("0.28"),
            "insufficient reserve for last check")
    require(first_cost() + sum(map(Decimal,confirm24.BUDGET.values())) <= Decimal("0.28"),
            "insufficient reserve for confirmation")
    sources, results = {}, {}
    for g in (*BUDGET, "confirm", "release"):
        data, fingerprint = load(OUT / f"trial24-{g}.json")
        sources[g] = dict(selected(g)[1], sha256=fingerprint, time=data["time"])
        results[g] = inspect(data,g)
    stats = [v for group in results.values() for v in group.values()]
    amount = sum(Decimal(v["known_subtotal_usd"]) for v in stats)
    reserve = sum(Decimal(v["timeout_reserve_usd"]) for v in stats)
    unknown = sum(v["unknown_calls"] for v in stats)
    limit = sum(Decimal(x) for limits in BUDGET.values() for x in limits)
    require(amount + reserve <= limit == Decimal("0.280"), "above budget")
    billing = dict(calls=sum(v["calls"] for v in stats), unknown_calls=unknown, known_subtotal_usd=str(amount),
                   total_usd=None if unknown else str(amount), timeout_reserve_usd=str(reserve), limit_usd=str(limit))
    return dict(code=release24.FINAL, confirmation_code=confirm24.FINAL,
                confirmation_archive=frozen(confirm24.FINAL), initial_code=CODE, initial_archive=frozen(CODE),
                profiles=pilot.APPROVED_PROFILES, postgres=data["postgres"], inputs=sources,
                references=BASE, results=results, billing=billing, audit=pilot.file_hash(Path(__file__)))


if __name__ == "__main__":
    report = build()
    if REPORT.exists():
        require(load(REPORT)[0] == report, "changed report")
    else:
        with REPORT.open("x", encoding="utf8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
    print(report["billing"])
    for group, results in report["results"].items():
        for n,v in results.items():
            print(group, n, v["passed"], v["passed_under_023_rules"], v["first_failures"])