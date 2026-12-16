"""Isolate the server question policy with identical offline readings. No live credentials."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
OLD = "3e85402b06055b32d64e8a32b6f2f7f72c4da0df21dfaf7b32b02e098dd8f790"
ARCHIVE = ROOT / "outputs/AXON-0.23-3e85402b0605.zip"
SHA = "2bcdfc89ef3f249706903efe476d8571a9323507399c0f881a3961b6a3d80d6c"
OUTPUT = ROOT / "outputs/pilot/control24-final.json"


def run_one(root):
    # Both revisions use the frozen scripts from the same banks. Historical
    # imports and database setup come from that revision in a clean interpreter.
    sys.path[:0] = [str(root), str(root / "tests")]
    from pilot24 import plan
    from release24 import FINAL as CODE
    from pilot23 import measure, pilot, require
    version = pilot.code_hash()
    require(pilot.ROOT == root and version == (CODE if root == ROOT else OLD), "wrong sources")
    result = {}
    with patch("tools.pilot_meter.remote", side_effect=AssertionError("network forbidden")) as network, \
            pilot.database() as (admin, profiles, postgres):
        require(profiles == pilot.APPROVED_PROFILES, "different profiles")
        for group in ("repeat","new"):
            cases, _ = plan(group, offline=True)
            meter = pilot.Meter("openai", None, live=False, max_calls=72, budget=Decimal(0))
            rows = [measure(case, admin, meter) for case in cases]
            require(not meter.stop and len(rows) == 8 and len(cases) == 8, "incomplete control")
            counts = Counter()
            outcomes = {}
            for r in rows:
                seen = set()
                prior = None
                for t in r["turns"]:
                    key = t["asked"]
                    if key:
                        counts["asked"] += 1
                        counts["repeat"] += key in seen
                        counts["consecutive"] += key == prior
                        seen.add(key)
                    counts["deferred"] += bool(t["deferred_question"])
                    counts["state_errors"] += bool(t["mismatch"])
                    prior = key
                outcomes[r["id"]] = dict(passed=r["passed"], asked=[t["asked"] for t in r["turns"]],
                    held=[t["deferred_question"] for t in r["turns"]], errors=[t["errors"] for t in r["turns"]])
            result[group] = dict(readings=pilot.digest(cases), calls=len(meter.calls),
                                 summary=dict(counts), outcomes=outcomes)
        network.assert_not_called()
    require(pilot.code_hash() == version, "changed build")
    return dict(code=version, profiles=profiles, postgres=postgres, results=result)


def run():
    from pilot24 import pilot, require
    require(sha256(ARCHIVE.read_bytes()).hexdigest() == SHA, "unverified 0.23")
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        with ZipFile(ARCHIVE) as archive:
            files = json.loads(archive.read("manifest.json"))["files"]
            for name, checksum in files.items():
                if not name.startswith(("architecture/", "axon/", "tools/", "tests/")) and name not in (
                        "manage.py", "requirements.txt"):
                    continue
                require((root / name).resolve().is_relative_to(root) and
                        sha256(archive.read(name)).hexdigest() == checksum, "source mismatch")
                archive.extract(name, root)
        runs = []
        for path in (root, ROOT):
            out = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--worker"],
                                 cwd=path, check=True, capture_output=True)
            runs.append(json.loads(out.stdout.splitlines()[-1]))
    a,b = runs
    require(a["profiles"] == b["profiles"] and a["postgres"] == b["postgres"]
            and all(a["results"][k]["readings"] == b["results"][k]["readings"] for k in ("repeat","new")),
            "unpaired controls")
    return dict(mode="scripted", before=a, after=b, archive=SHA, script=pilot.file_hash(Path(__file__)))


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        print(json.dumps(run_one(Path.cwd().resolve())))
    elif len(sys.argv) == 1:
        report = run()
        if OUTPUT.exists():
            if report != json.loads(OUTPUT.read_bytes()):
                raise ValueError("control changed")
        else:
            with OUTPUT.open("x", encoding="utf8") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
        for name in ("before","after"):
            print(name, [v["summary"] for v in report[name]["results"].values()])
    else:
        raise SystemExit("unexpected arguments")