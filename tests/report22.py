"""Recreate the 0.22 report without model access or client content."""
from decimal import Decimal
from hashlib import sha256
import argparse
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from audit22 import ORIGINAL, TAIL, run, require, pilot, unique
from report21 import matched_availability
import feedback22
import probe22


def frozen_sources():
    """Only the response renderer and its tests may differ after the comparative trial."""
    current = [ROOT / "manage.py", ROOT / "requirements.txt"]
    for folder in ("architecture", "axon", "tools"):
        current.extend((ROOT / folder).rglob("*.py"))
    files = {f.relative_to(ROOT).as_posix(): f for f in current}
    archive = ROOT / "outputs/pilot/sources-3f2b4ac1d163.zip"
    h = sha256()
    with zipfile.ZipFile(archive) as z:
        names = sorted(z.namelist())
        require(len(names) == len(set(names)) and set(names) == files.keys() - {"axon/test_number22.py"},
                "unexpected trial sources")
        changed = []
        for name in names:
            data = z.read(name).replace(b"\r\n", b"\n")
            h.update(name.encode() + b"\0" + sha256(data).digest())
            if files[name].read_bytes().replace(b"\r\n", b"\n") != data:
                changed.append(name)
    require(h.hexdigest() == probe22.CODE and pilot.code_hash() == feedback22.CODE
            and changed == ["axon/core/questions.py", "axon/workflow.py"], "unexpected revisions")
    turns = [step for case in pilot.read_suite("trial20")[0] for step in case["turns"]]
    return dict(sha256=sha256(archive.read_bytes()).hexdigest(), trial=probe22.CODE, release=feedback22.CODE,
                changed=changed, added=["axon/test_number22.py"],
                decimal_only_inputs=sum(t["text"].strip().isdecimal() for t in turns))


def probe(module, postgres):
    raw = module.OUT.read_bytes()
    data = json.loads(raw, object_pairs_hook=unique)
    module.validate(data)
    require(data["postgres"] == postgres, "database version changed")
    return dict(sha256=sha256(raw).hexdigest(), time=data["time"], code=data["code"],
                results=data["results"], stopped=data["stopped"])


def total(trial, probes):
    items = [trial] + [v["billing"] for p in probes for v in p["results"].values()]
    known = sum(Decimal(v["known_subtotal_usd"]) for v in items)
    missing = sum(v["unknown_calls"] for v in items)
    return dict(known_subtotal_usd=str(known), calls=sum(v["calls"] for v in items),
                unknown_calls=missing, total_usd=str(known) if missing == 0 else None)


def build(path, supplements=()):
    data = run(path, probe22.CODE, supplements)
    before = json.loads(ORIGINAL.read_bytes())["rows"]
    before["openai"].extend(json.loads(TAIL.read_bytes())["rows"])
    after = json.loads(path.read_bytes())["rows"]
    for suffix in supplements:
        more = json.loads(suffix.read_bytes())
        after[more["summary"]["candidate"]].extend(more["rows"])
    for name, result in data["results"].items():
        result["paired"]["both_apis_ok"] = matched_availability(before[name], after[name])
    data["revisions"] = frozen_sources()
    data["period"] = probe(probe22, data["postgres"])
    data["feedback"] = probe(feedback22, data["postgres"])
    data["all_22"] = total(data["billing"], [data["period"], data["feedback"]])
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--supplement", type=Path, action="append", default=[])
    args = parser.parse_args()
    print(json.dumps(build(args.trial, args.supplement), ensure_ascii=False, indent=2))
