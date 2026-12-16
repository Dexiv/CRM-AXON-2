"""Print a reproducible identity for the tested code, fixture inputs and runtime."""
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import platform

ROOT = Path(__file__).resolve().parents[1]


def checksum(paths):
    digest = sha256()
    for path in sorted(paths, key=lambda p: p.relative_to(ROOT).as_posix()):
        content = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + sha256(content).digest())
    return digest.hexdigest()


if __name__ == "__main__":
    code = [ROOT / "manage.py", ROOT / "requirements.txt"]
    for package in ("architecture", "axon", "tools"):
        code.extend((ROOT / package).rglob("*.py"))
    data = [ROOT / "architecture/profiles/hotel.json", ROOT / "architecture/profiles/sport.json",
            ROOT / "axon/campaigns/sample.json", ROOT / "axon/supply.py",
            ROOT / "axon/core/process.py", ROOT / "axon/examples/support.json"]
    prompts = [ROOT / "axon/examples" / name for name in (
        "apparel.json", "florist.json", "hotel.assistant.json", "sport.assistant.json")]
    print(json.dumps({"code": checksum(code), "fixtures": checksum(data), "profiles": checksum(prompts),
                      "python": platform.python_version(), "django": version("django"),
                      "psycopg": version("psycopg"), "llm": None}, indent=2))

