"""All live measurements in 0.20. The supplement is included exactly once."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
from hashlib import sha256

from audit20 import ROOT, require, audit, ledger
from compare20 import compare
from tools import model_pilot as pilot
import probe20
import probe20_retest


DIRECTORY = ROOT / "outputs/pilot"


def report(final):
    main = DIRECTORY / "live-6b1474a5d5e1.json"
    extra = DIRECTORY / "supplement20-6b1474a5d5e1.json"
    comparison = compare(main, extra)
    totals = {k: [] for k in pilot.PANELS["core"]}
    versions = {}
    def record(tag, path, data):
        for name, rows in data["rows"].items():
            totals[name].extend(c for row in rows for t in row["turns"] for c in t["calls"])
        versions[tag] = dict(code=data["code"], file=path.name, sha256=sha256(path.read_bytes()).hexdigest())

    combined = json.loads(main.read_bytes())
    combined["rows"]["openai"].extend(json.loads(extra.read_bytes())["rows"])
    record("main", main, combined)
    versions["main"]["supplement_sha256"] = comparison["supplement_sha256"]
    checks = {}
    for tag, path, module in (("control", DIRECTORY / "live-44e6ef0c10cb.json", probe20),
                              ("retest", final, probe20_retest)):
        data = json.loads(path.read_bytes())
        require(data["suite"] == "check20" and data["code"] == module.CODE, "wrong checkpoint")
        checks[tag] = audit(data)["results"]
        record(tag, path, data)
        sample = json.loads(module.OUT.read_bytes())
        require(sample["code"] == module.CODE and sample["profiles"] == pilot.APPROVED_PROFILES
                and sample["script"] == pilot.file_hash(Path(module.__file__))
                and sample["outcomes"] == module.outcomes(sample["rows"]), "probe mismatch")
        record(tag + "_probe", module.OUT, sample)
    amounts = {name: ledger(name, calls) for name, calls in totals.items()}
    known = sum(Decimal(info["known_subtotal_usd"]) for info in amounts.values())
    unknown = sum(info["unknown_calls"] for info in amounts.values())
    return dict(versions=versions, checks=checks, providers=amounts,
                calls=sum(len(c) for c in totals.values()), unknown_calls=unknown,
                known_subtotal_usd=str(known), total_usd=None if unknown else str(known))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("final", type=Path)
    print(json.dumps(report(parser.parse_args().final), indent=2))

