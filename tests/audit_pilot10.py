"""Offline integrity and cost check for the paired continuity pilot."""
import json
import sys
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from audit_pilot09 import audit_group, require, code_hash, read_suite, APPROVED_PROFILES


def pilot_version():
    """Verify both the shipped tree and the exact pre-review editor used in the run."""
    root = Path(__file__).resolve().parents[1]
    live = "dc0e75e8c43fefd06271dba5d9348e4bb6363575ca4d7feb03541f2e5a092b84"
    current = code_hash()
    if current == live:
        return live
    require(current == "c9260d65f8388b1a43567961437e624bf99694fc894ec1f37bfc39acedf9e650", "release version")
    files = [root / "manage.py", root / "requirements.txt"]
    for package in ("architecture", "axon", "tools"):
        files.extend((root / package).rglob("*.py"))
    digest = sha256()
    with ZipFile(root / "outputs/pilot/continuity10-editor-before-review.zip") as archive:
        require(set(archive.namelist()) == {"axon/editor.py", "axon/test_editor.py"}, "editor archive")
        for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
            name = path.relative_to(root).as_posix()
            contents = archive.read(name) if name in archive.namelist() else path.read_bytes()
            digest.update(name.encode() + b"\0" + sha256(contents.replace(b"\r\n", b"\n")).digest())
    require(digest.hexdigest() == live, "pilot version")
    return live


def audit(raw):
    data = json.loads(raw)
    cases, metadata = read_suite("continuity")
    require(data["mode"] == "live" and not data["smoke"] and data["code"] == pilot_version(), "version")
    require(all(data[k] == v for k, v in metadata.items())
            and data["profiles"] == APPROVED_PROFILES, "inputs")
    models = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5-5"}
    require(data["rows"].keys() == models.keys() and len(data["summary"]) == 2
            and {s["candidate"] for s in data["summary"]} == models.keys(), "panel")
    results = {"sha256": sha256(raw).hexdigest()}
    for item in data["summary"]:
        name = item["candidate"]
        model = models[name]
        require(item["complete"] and not item["stopped"] and item["model"] == model
                and item["repeats"] == 1, "incomplete or unexpected model")
        require(data["rates_per_million"][name] == [model, "0.10", "0.50", "0.01", "0.125"], "rates")
        rows = data["rows"][name]
        totals = audit_group(rows, cases, model)
        require(all(totals[k] == item[k] for k in ("turns", "passed", "calls"))
                and totals["errors"] == item["issues"]
                and totals["p50_ms"] == item["p50_turn_ms"]
                and totals["p95_ms"] == item["p95_turn_ms"]
                and Decimal(totals["usd"]) == Decimal(item["total_usd"]), "summary")
        results[name] = {"totals": totals, "rows": [
            {"id": r["id"], "passed": r["passed"], "steps": len(r["turns"]),
             "issues": [{"step": t["step"], "errors": t["errors"], "checks": t["checks"],
                         "reason": t["reason"], "mismatch": t["mismatch"]}
                        for t in r["turns"] if t["errors"]]} for r in rows]}
    return results


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1]).read_bytes()), indent=2))

