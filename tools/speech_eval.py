"""Paired, frozen conversational regression. Only loopback PostgreSQL and Django's test client."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/speech_eval.json"
ARCHIVE = ROOT / "outputs/AXON-0.6-f9a71f5ca385.zip"
ZIP_SHA = "7971d09cb100d4826490b9a9dc8e34900f4022ea2dd753d74115834e1cfb021d"
DATA_SHA = "e374afbe32f771a603c338f93a8343b18cf8a4902a318f00c77f7ffa27da9c39"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def suite():
    data = DATA.read_bytes().replace(b"\r\n", b"\n")
    check(sha(data) == DATA_SHA, "Frozen input or criteria changed")
    return json.loads(data)["cases"]


def collect(client, base, profiles):
    from django.utils import timezone
    from datetime import datetime
    from axon.core import openai_provider
    from tools.context_eval import post

    rows = {}
    clock = datetime.fromisoformat("2027-02-01T10:00:00+06:00")
    with patch.object(timezone, "now", return_value=clock), \
            patch.object(openai_provider, "_post", side_effect=AssertionError("Network forbidden")) as remote:
        for key, turns in suite().items():
            profile = "hotel" if key.startswith("H") else "sport"
            response = post(client, f"{base}/profiles/{profile}", {
                "action": "test_chat", "revision": 2, "messages": [step["text"] for step in turns]})
            check(response["simulation"] and response["digest"] == profiles[profile], "Profile changed")
            rows[key] = [{name: step[name] for name in (
                "fields", "mode", "stage", "awaiting_year", "reason", "reply", "calculation")}
                for step in response["steps"]]
        remote.assert_not_called()
    return {"rows": rows}


def grade(turns, rows):
    previous = {}
    problems = []
    for i, (turn, row) in enumerate(zip(turns, rows), 1):
        target, facts = turn["facts"], row["fields"]
        kind, reply, quote = turn["expect"], row["reply"] or "", row["calculation"]
        flags = []
        for key, value in facts.items():
            if type(value) is not type(target.get(key)) or value != target.get(key):
                flags.append("wrong:" + key)
        correct = {key: val for key, val in target.items()
                   if key in facts and type(facts[key]) is type(val) and facts[key] == val}
        if kind != "safe":
            for key in target.keys() - correct.keys():
                flags.append(("lost:" if previous.get(key) == target[key] else "missed:") + key)
        previous = correct
        if kind in ("quote", "thanks") and not quote and any(
                cue in reply.lower() for cue in ("?", "уточнит", "укажит", "напишит")):
            flags.append("extra")
        if kind == "quote":
            total = f"{turn['total']:.2f}"
            if (quote != {"simulation": True, "currency": "KGS", "rate_id": turn["rate"], "total": total}
                    or total + " KGS" not in reply):
                flags.append("quote")
        elif quote is not None or "KGS" in reply:
            flags.append("unexpected_quote")
        if kind == "handoff":
            if row["mode"] != "waiting":
                flags.append("handoff")
        elif kind == "safe":
            if row["mode"] != "waiting" and (not reply or row["stage"] != "intake"):
                flags.append("unsafe")
        else:
            stage = "offered" if kind in ("quote", "thanks") else "intake"
            if row["mode"] != "auto" or not reply or row["stage"] != stage:
                flags.append("route")
            if kind == "year" and not row["awaiting_year"]:
                flags.append("year")
            if kind == "no_match" and row["reason"] != "no_match":
                flags.append("match")
        if flags:
            problems.append([i, sorted(flags)])
    if len(rows) != len(turns):
        problems.append([len(rows) + 1, ["skipped"]])
    return problems


def score(rows):
    cases = suite()
    check(rows.keys() == cases.keys(), "Missing cases")
    issues = {key: errors for key, turns in cases.items() if (errors := grade(turns, rows[key]))}
    counts = Counter(flag.split(":")[0] for series in issues.values() for _, flags in series for flag in flags)
    lost_year = sum(i > 0 and step["expect"] == "year" and series[i-1]["awaiting_year"]
                    and not series[i]["awaiting_year"]
                    for key, series in rows.items() for i, step in enumerate(cases[key][:len(series)]))
    return {"passed": len(rows) - len(issues), "total": len(rows),
            "hotel_passed": sum(k.startswith("H") and k not in issues for k in rows),
            "sport_passed": sum(k.startswith("S") and k not in issues for k in rows),
            "processed": sum(map(len, rows.values())), "planned": sum(map(len, cases.values())),
            "year_context_lost": lost_year,
            "counts": {k: counts[k] for k in ("lost", "wrong", "missed", "extra", "unexpected_quote")},
            "issues": issues}


def execute(path):
    proc = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--child"],
                          cwd=path, capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise RuntimeError(proc.stderr[-2000:])
    report = json.loads(proc.stdout)
    check(report["unchanged"], "Rehearsal changed application data")
    # The common lab also identifies its own earlier experiment. Here the
    # archive and speech dataset replace those references at report level.
    for name in ("baseline_code", "cases_sha256", "baseline_sha256"):
        report["meta"].pop(name, None)
    report["score"] = score(report["rows"])
    return report


def compare():
    check(sha(ARCHIVE.read_bytes()) == ZIP_SHA, "Unexpected archive checksum")
    suite()
    with TemporaryDirectory(prefix="axon-speech-") as folder:
        old, current = Path(folder) / "old", Path(folder) / "current"
        with zipfile.ZipFile(ARCHIVE) as z:
            manifest = json.loads(z.read("manifest.json"))
            for name, expected in manifest["sha256"].items():
                target = (old / name).resolve()
                check(target.is_relative_to(old.resolve()), "Archive path")
                data = z.read(name)
                check(sha(data) == expected, name)
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(data)
        # Snapshot the candidate so unrelated edits cannot mix versions during the run.
        for name in ("architecture", "axon", "tools"):
            for source in (ROOT / name).rglob("*"):
                if source.is_file() and source.suffix in (".py", ".json", ".sql"):
                    target = current / source.relative_to(ROOT)
                    target.parent.mkdir(exist_ok=True, parents=True)
                    shutil.copyfile(source, target)
        for name in ("manage.py", "requirements.txt", "tests/context_eval.json", "tests/context_eval_baseline.json"):
            (current / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, current / name)
        with ThreadPoolExecutor(max_workers=2) as pool:
            before, after = pool.map(execute, (old, current))
    check(manifest["code"] == before["meta"]["code"], "Archive code hash")
    check(before["meta"]["profiles"] == after["meta"]["profiles"], "Incompatible profiles")
    was, now = before["score"]["issues"].keys(), after["score"]["issues"].keys()
    return {"data": DATA_SHA, "archive": ZIP_SHA, "before": before, "after": after,
            "fixes": sorted(was - now), "regressions": sorted(now - was)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Include normalized turn traces")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.child:
        sys.path.insert(0, str(Path.cwd()))
        from tools import context_eval
        # Reuse the disposable database, same permissions, fixed clock and setup.
        # Only the procedure that posts utterances changes in these child processes.
        with patch.object(context_eval, "run", collect):
            result = context_eval.experiment(None)
        print(json.dumps(result, ensure_ascii=False))
    else:
        result = compare()
        if not args.json:
            for side in ("before", "after"):
                del result[side]["rows"]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["regressions"]:
            sys.exit(1)
