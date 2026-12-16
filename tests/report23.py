"""Rebuild 0.23 results from redacted calls. No network, keys or database."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pilot23 import CODE, ROOT, PANEL, pilot, plan
import recheck23
import audit22
from audit20 import require, section, check_rows
from paired21 import paired
from report21 import matched_availability

OUT = ROOT / "outputs/pilot"
BASE = OUT / "live-00587b5eafeb.json"
TAILS = [OUT / name for name in ["supplement22-openai-ce7b11511ed6.json","last22-openai-d20cb2bf4ad8.json"]]
REPORT = OUT / "report23.json"
REFERENCE = "3f2b4ac1d1635383bf4c611983d02dd74f83edaaacd64c48c1ada301b3b394f4"


def frozen(code):
    archive = OUT / ("sources-" + code[:12] + ".zip")
    h = sha256()
    with zipfile.ZipFile(archive) as z:
        paths = z.namelist()
        require(len(paths) == len(set(paths)), "duplicate source")
        for path in sorted(paths):
            h.update(path.encode() + b"\0" + sha256(z.read(path).replace(b"\r\n", b"\n")).digest())
    require(h.hexdigest() == code, "different pilot build")
    return sha256(archive.read_bytes()).hexdigest()


def targets(cases, rows):
    # A missing field after a bad first turn does not demonstrate successful deletion.
    results = {}
    for case, row in zip(cases, rows):
        before, target = [t["facts"] for t in case["turns"][:2]]
        removed = sorted(before.keys() - target.keys())
        changed = sorted(k for k in before.keys() & target.keys() if before[k] != target[k])
        kind = "withdraw" if removed else ("replace" if changed else "retain")
        turns = row["turns"]
        observed = len(turns) >= 2
        eligible = observed and not turns[0]["errors"]
        current = turns[1] if observed else {}
        verified = any(t["code"] == "verified" for t in current.get("checks", []))
        result = dict(kind=kind, clean_start=eligible, observed=observed,
                      target_pass=eligible and not current["errors"],
                      correct_state=eligible and not current["mismatch"],
                      verified=verified, asked=current.get("asked"),
                      removed=removed, changed=changed, errors=current.get("errors"))
        if result["target_pass"] and removed:
            require(verified and current["calls"][-1]["verification"], "no independent reading")
        results[case["id"]] = result
    return results


def inspect(data, group, baseline):
    cases, settings = recheck23.settings() if group == "final" else plan(group)
    require(data["mode"] == "live" and data["profiles"] == pilot.APPROVED_PROFILES == baseline["profiles"]
            and data["postgres"] == baseline["postgres"] and set(data["rows"]) == set(data["stopped"]) == set(PANEL)
            and all(data[k] == v for k,v in settings.items()), "incompatible experiment")
    result = {}
    for name in PANEL:
        rows, stop = data["rows"][name], data["stopped"][name]
        check_rows(rows, cases, 1, stop)
        turns = [t for r in rows for t in r["turns"]]
        for row, case in zip(rows, cases):
            audit22.verify_grades(row, case)
        bound = settings["budget_per_provider"]
        audit22.verify_calls(name, turns, stop, Decimal(bound[name] if group == "final" else bound),
                             settings["max_calls"], allowance=settings["timeout_allowance"])
        calls = [c for t in turns for c in t["calls"]]
        require(all((c.get("timeout_scope") in ("socket", "turn")) == (c.get("failure_code") == "timeout")
                    for c in calls), "invalid timeout phase")
        aggregate = dict(overall=section(name, rows, cases, 1), stopped=stop,
                         complete=not stop and len(rows) == len(cases))
        stats = audit22.metrics(aggregate, rows, cases)
        stats["timeout_scope"] = dict(Counter(c["timeout_scope"] for c in calls if c.get("timeout_scope")))
        stats["failures"] = {r["id"]: next([t["step"], t["errors"], t["mismatch"]] for t in r["turns"]
                                           if t["errors"]) for r in rows if not r["passed"]}
        if group in ("new", "final"):
            stats["targets"] = targets(cases, rows)
        result[name] = stats
    return result


def build():
    baseline = audit22.run(BASE, REFERENCE, TAILS)
    old = json.loads(BASE.read_bytes())["rows"]
    for tail in TAILS:
        old["openai"].extend(json.loads(tail.read_bytes())["rows"])
    reports, sources = {}, {}
    raw_rows = {}
    for group in ("new", "final", "trial20"):
        path = OUT / f"trial23-{group}.json"
        raw = path.read_bytes()
        data = json.loads(raw, object_pairs_hook=audit22.unique)
        raw_rows[group] = data["rows"]
        sources[group] = dict((recheck23.settings() if group == "final" else plan(group))[1],
                              sha256=sha256(raw).hexdigest(), time=data["time"])
        reports[group] = inspect(data, group, baseline)
    pairs = {}
    for name in PANEL:
        left, right = old[name], data["rows"][name]
        pairs[name] = dict(paired=paired(left, right, plan("trial20")[0], 1),
                           clean_transport_subset=matched_availability(left, right),
                           prior_passed=baseline["results"][name]["candidate"]["passed"])
        pairs[name]["recheck"] = paired(raw_rows["new"][name], raw_rows["final"][name], plan("new")[0], 1)
    stats = [s for group in reports.values() for s in group.values()]
    unknown = sum(s["unknown_calls"] for s in stats)
    amount = str(sum(Decimal(s["known_subtotal_usd"]) for s in stats))
    billing = dict(calls=sum(s["calls"] for s in stats), unknown_calls=unknown, known_subtotal_usd=amount,
                   total_usd=None if unknown else amount,
                   reserved_timeouts_usd=str(sum(Decimal(s["timeout_reserve_usd"]) for s in stats)))
    # Include unknown costs conservatively in the accounting envelope.
    require(Decimal(amount) + Decimal(billing["reserved_timeouts_usd"]) <= Decimal("0.280"),
            "above pilot envelope")
    require(pilot.code_hash() == recheck23.FINAL, "changed release")
    return dict(source_sha256=frozen(CODE), reference=REFERENCE, input=sources, profiles=baseline["profiles"],
                postgres=baseline["postgres"], clock=pilot.START.isoformat(), comparison=pairs,
                results=reports, billing=billing)


if __name__ == "__main__":
    result = build()
    if REPORT.exists():
        require(result == json.loads(REPORT.read_bytes(), object_pairs_hook=audit22.unique), "different report")
    else:
        with REPORT.open("x", encoding="utf8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
    print(result["billing"])
    for group, values in result["results"].items():
        for n, v in values.items():
            print(group, n, v["passed"], "/", v["planned"], v["failures"])