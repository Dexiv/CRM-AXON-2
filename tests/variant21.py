"""Compare a single prompt change in a disposable copy. Never mutate an ongoing trial."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import subprocess
import sys
import zipfile
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BASE = "8e73978b288e666d40edeb2a9598af5b4fbf11e8052dc84be0f93fa53c69779f"
TARGET = "0d878fb040abc493c13195930a6094b1ed82fa2415920764540658217aaf7d84"
SOURCE = "outputs/pilot/sources-8e73978b288e.zip"
WORDING = '''_SUPPLEMENT = """
Final intent rule for this turn. There is one unanswered field in asked.
After extracting facts, classify the message as a whole. If it only supplies new facts for
OTHER fields of the current request, you MUST return supplement, with changes and empty ask,
instead of update. This overrides the generic update rule for both extraction and review.
Courtesy, fillers and linking words are fine. The new facts need not answer the question.
Look at the actual meaning of the asked field. Two details of the same purchase can be
independent. An explicit absence for a different field can also be an addition.
Use ordinary update for an answer to the asked field, a correction, withdrawal, or restatement.
Never use supplement with another topic, uncertainty, conditions, a question, a pause or a
reference to the asked detail or to the previous clarification. Preserve all safety rules.
Keep evidence precise. When unsure do not use supplement."""'''


def candidate(text):
    return text[:text.index("_SUPPLEMENT = ")] + WORDING + "\n" + text[text.index("_WITHDRAW = "):]


def materialize(folder):
    with zipfile.ZipFile(ROOT / "outputs/AXON-0.20-5251ae95b2b0.zip") as old:
        manifest = json.loads(old.read("manifest.json"))
    for name in manifest["files"]:
        if name.startswith("outputs/") or name.endswith(".py"):
            continue
        path = folder / name
        if not path.resolve().is_relative_to(folder.resolve()):
            raise ValueError("invalid target")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((ROOT / name).read_bytes())
    h = sha256()
    with zipfile.ZipFile(ROOT / SOURCE) as sources:
        for name in sorted(sources.namelist()):
            data = sources.read(name).replace(b"\r\n", b"\n")
            h.update(name.encode() + b"\0" + sha256(data).digest())
            if name == "axon/core/model_transport.py":
                data = candidate(data.decode()).encode()
            path = folder / name
            if not path.resolve().is_relative_to(folder.resolve()):
                raise ValueError("invalid target")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    if h.hexdigest() != BASE:
        raise ValueError("source changed")
    for name in ("probe20", "probe21", "audit20"):
        path = Path("tests", name + ".py")
        text = (ROOT / path).read_text("utf8")
        if name == "probe21":
            text = text.replace(BASE, TARGET).replace("probe21.json", "probe21b.json")
        (folder / path).parent.mkdir(exist_ok=True)
        (folder / path).write_bytes(text.encode())
    (folder / "outputs/pilot").mkdir(parents=True)
    actual = subprocess.check_output([sys.executable, "-B", "-c",
        "from tools.context_eval import code_hash; print(code_hash())"], cwd=folder).decode().strip()
    if actual != TARGET:
        raise ValueError("candidate changed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    rel = Path("outputs/pilot/probe21b.json")
    with TemporaryDirectory(prefix="axon-wording-") as tmp:
        work = Path(tmp)
        materialize(work)
        if (ROOT / rel).exists():
            if args.live:
                parser.error("report already exists")
            (work / rel).write_bytes((ROOT / rel).read_bytes())
        cmd = [sys.executable, "-B", "tests/probe21.py"]
        if args.live:
            cmd.append("--live")
        subprocess.run(cmd, cwd=work, check=True)
        if args.live:
            data = (work / rel).read_bytes()
            if json.loads(data)["code"] != TARGET:
                raise ValueError("invalid revision")
            with (ROOT / rel).open("xb") as stream:
                stream.write(data)


if __name__ == "__main__":
    main()
