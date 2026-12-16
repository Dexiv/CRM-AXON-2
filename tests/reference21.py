"""Run the locked 0.20 reference in an isolated temporary directory. Offline by default."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "outputs/AXON-0.20-5251ae95b2b0.zip"
EXPECTED = "629b1e3bbe113d2d8002dd18fbaa25f7c54ce4554c2ff35cbaaed60a17e22270"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if sha256(ARCHIVE.read_bytes()).hexdigest() != EXPECTED:
        raise ValueError("unrecognized reference")
    with TemporaryDirectory(prefix="axon-reference-") as directory, ZipFile(ARCHIVE) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        for name, digest in manifest["files"].items():
            if name.startswith("outputs/"):
                continue
            dest = Path(directory) / name
            data = archive.read(name)
            if not dest.resolve().is_relative_to(Path(directory).resolve()) or sha256(data).hexdigest() != digest:
                raise ValueError("invalid archived file")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        cmd = [sys.executable, "-B", "tools/model_pilot.py", "--suite", "trial20", "--provider", "core"]
        if args.live:
            cmd.extend(["--live", "--prompt-keys", "--budget", "0.10", "--max-calls", "204"])
        process = subprocess.run(cmd, cwd=directory)
        if args.live:
            src, = (Path(directory) / "outputs/pilot").glob("live-*.json")
            report = json.loads(src.read_bytes())
            if report["code"] != manifest["code"] or report["profiles"] != manifest["profiles"]:
                raise ValueError("reference changed")
            target = ROOT / "outputs/pilot" / src.name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                output.write(src.read_bytes())
            print("reference", target.name)
        return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())

