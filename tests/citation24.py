"""Repeat the 0.23 offline citation comparison against the current release."""
import json
from pathlib import Path
from unittest.mock import patch

import citation23
from release24 import FINAL, OUT, pilot, require


if __name__ == "__main__":
    with patch.object(citation23, "FINAL", FINAL):
        report = citation23.run()
    report["runner"] = pilot.file_hash(Path(__file__))
    path = OUT / "citation24-final.json"
    if path.exists():
        require(json.loads(path.read_bytes()) == report, "changed report")
    else:
        with path.open("x", encoding="utf8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
    for key, row in report["findings"].items():
        print(key, [(mode, record["passed"], record["calls"]) for mode, record in row.items()])
