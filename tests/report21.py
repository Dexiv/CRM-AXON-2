"""Companion audit for AXON 0.21. Separate the initial failure from downstream errors."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit20 import check_rows, ledger, require, section as summarize_rows
from paired21 import compare, observed, paired, pilot
import probe21
import variant21
import period21


def calls(row):
    return [c for t in row["turns"] for c in t["calls"]]


def incidents(rows):
    counts = Counter()
    records = []
    for row in rows:
        if row["passed"]:
            continue
        step = next((t for t in row["turns"] if t["errors"]), None)
        if step is None:
            kind = "interrupted"
        elif any(c["status"] != "ok" for c in step["calls"]):
            kind = "api"
        elif step["reason"]:
            kind = step["reason"]
        else:
            kind = step["errors"][0]
        counts[kind] += 1
        records.append(dict(case=row["id"], step=step["step"] if step else None, first=kind,
                            checks=[check["code"] for check in step.get("checks", [])] if step else []))
    return dict(first_failure=dict(counts), cases=records)


def matched_availability(left, right):
    # Post-hoc descriptive subset. A longer dialogue creates more exposure to API failures.
    def usable(rows):
        return {r["id"]: r["passed"] for r in rows if r["finished"]
                and all(t["calls"] and all(c["status"] == "ok" for c in t["calls"]) for t in r["turns"])}
    a, b = map(usable, (left, right))
    both = sorted(a.keys() & b.keys())
    return dict(cases=both, n=len(both), baseline=sum(a[i] for i in both), candidate=sum(b[i] for i in both))


def continuation(path, final, release, parent):
    content = path.read_bytes()
    data = json.loads(content)
    cases = pilot.read_suite("trial20")[0]
    require(len(final["rows"]["openai"]) == 15 and parent["stopped"] == "provider_error"
            and data["source"] == pilot.file_hash(release)
            and data["script"] == pilot.file_hash(Path(__file__).with_name("supplement21.py"))
            and all(final[k] == data[k] for k in ("code", "profiles", "postgres")), "wrong continuation")
    group, stop = data["rows"], data["summary"]["stopped"]
    check_rows(group, cases[15:], 1, stop)
    meter = pilot.Meter("openai", None, live=True, max_calls=data["max_calls"], budget=Decimal(data["budget"]))
    meter.calls = [c for row in group for c in calls(row)]
    meter.stop = stop
    meter.spent = Decimal(ledger("openai", meter.calls)["known_subtotal_usd"])
    require(len(meter.calls) <= meter.max_calls == 54 and meter.spent <= meter.budget == Decimal("0.02")
            and pilot.summarize(group, meter, cases[15:], 1) == data["summary"], "wrong charges")
    source = dict(sha256=sha256(content).hexdigest(), time=data["time"], code=data["code"],
                  max_calls=meter.max_calls, budget=data["budget"], stopped=stop,
                  passed=sum(row["passed"] for row in group), attempted=len(group))
    return source, group


def report(ref, candidate, alternative=None, release=None, period=None, supplement=None):
    result = compare(ref, candidate)
    require(result["repeats"] == 1, "wrong trial")
    raw = probe21.OUT.read_bytes()
    refs = [json.loads(path.read_bytes()) for path in (ref, candidate)]
    extra = json.loads(raw)
    require(extra["code"] == result["sources"]["candidate"]["code"] == probe21.CODE
            and extra["profiles"] == pilot.APPROVED_PROFILES and extra["mode"] == "live"
            and extra["postgres"] == refs[1]["postgres"] and extra["cases"] == pilot.digest(probe21.probes())
            and extra["script"] == pilot.file_hash(Path(probe21.__file__))
            and extra["budget_per_provider"] == probe21.LIMIT
            and extra["results"] == probe21.assess(extra["rows"]), "incompatible probes")
    result["sources"]["probes"] = dict(sha256=sha256(raw).hexdigest(), time=extra["time"], code=extra["code"])
    if alternative:
        content = alternative.read_bytes()
        alt = json.loads(content)
        expected = Path(probe21.__file__).read_text("utf8").replace(variant21.BASE, variant21.TARGET)
        expected = expected.replace("probe21.json", "probe21b.json")
        require(alt["code"] == variant21.TARGET and alt["script"] == sha256(expected.encode()).hexdigest()
                and all(alt[k] == extra[k] for k in ("cases", "profiles", "mode", "budget_per_provider", "postgres"))
                and alt["results"] == probe21.assess(alt["rows"]), "wrong alternative")
        result["sources"]["alternative"] = dict(sha256=sha256(content).hexdigest(),
                                                  time=alt["time"], code=alt["code"])
    if release:
        latest = compare(ref, release, final=True)
        final = json.loads(release.read_bytes())
        require(alternative and latest["repeats"] == 1 and latest["sources"]["baseline"] == result["sources"]["baseline"]
                and latest["sources"]["candidate"]["time"] > result["sources"]["candidate"]["time"],
                "invalid final trial")
        result["sources"]["release"] = latest["sources"]["candidate"]
    if period:
        last_bytes = period.read_bytes()
        check = json.loads(last_bytes)
        period21.validate(check)
        require(release and check["postgres"] == extra["postgres"], "missing parent trial")
        result["sources"]["period"] = dict(sha256=sha256(last_bytes).hexdigest(), time=check["time"],
                                           code=check["code"], budget_per_provider=check["budget_per_provider"])
    if supplement:
        require(release, "missing parent")
        result["sources"]["supplement"], extra_rows = continuation(
            supplement, final, release, latest["results"]["openai"]["candidate"])
    total, unknown = Decimal(0), 0
    for name, section in result["results"].items():
        rows = [run["rows"][name] for run in refs]
        for tag, group in zip(("baseline", "candidate"), rows):
            section[tag].update(incidents(group))
        section["paired"]["without_api_incidents"] = matched_availability(*rows)
        section["probes"] = dict(**extra["results"][name], stopped=extra["stopped"][name])
        paid = [*rows, extra["rows"][name]]
        if alternative:
            section["alternative"] = dict(**alt["results"][name], stopped=alt["stopped"][name])
            paid.append(alt["rows"][name])
        if release:
            final_rows = final["rows"][name]
            last = latest["results"][name]
            if supplement and name == "openai":
                cases = pilot.read_suite("trial20")[0]
                section["release_before_supplement"] = last["candidate"]
                final_rows = final_rows + extra_rows
                full = summarize_rows(name, final_rows, cases, 1)
                stats = observed(dict(overall=full, stopped=result["sources"]["supplement"]["stopped"],
                                      complete=False), final_rows, cases)
                last = dict(candidate=stats, paired=paired(rows[0], final_rows, cases, 1))
            section["release"] = dict(**last["candidate"], **incidents(final_rows))
            section["release_vs_baseline"] = dict(**last["paired"],
                without_api_incidents=matched_availability(rows[0], final_rows))
            paid.append(final_rows)
        if period:
            section["period"] = dict(**check["results"][name], stopped=check["stopped"][name])
            paid.append(check["rows"][name])
        expenses = ledger(name, [c for group in paid for r in group for c in calls(r)])
        section["billing"] = expenses
        total += Decimal(expenses["known_subtotal_usd"])
        unknown += expenses["unknown_calls"]
    result["billing"] = dict(known_subtotal_usd=str(total), unknown_calls=unknown,
                             total_usd=None if unknown else str(total))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--alternative", type=Path)
    parser.add_argument("--release", type=Path)
    parser.add_argument("--period", type=Path)
    parser.add_argument("--supplement", type=Path)
    args = parser.parse_args()
    print(json.dumps(report(args.baseline, args.candidate, args.alternative, args.release, args.period, args.supplement), ensure_ascii=False, indent=2))
