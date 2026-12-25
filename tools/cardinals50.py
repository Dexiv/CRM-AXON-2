"""Build the read-only numeric reference from local source artifacts, without executing them."""
from ast import literal_eval
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

WHEEL = "beb20ce4c66d8e8f34dde1512a21f7c2a2aa3b068c60e230c4388d548ef3e3ca"
URL = "https://therussianblog.wordpress.com/russian-grammar/numbers/collective-numbers/"
DEST = Path(__file__).resolve().parents[1] / "axon" / "language"


def build(wheel, grammar):
    if sha256(wheel.read_bytes()).hexdigest() != WHEEL:
        raise ValueError("expected number-parser 0.3.2 wheel from PyPI")
    data = {}
    with ZipFile(wheel) as source:
        for lang in ("ru", "en", "ky"):
            text = source.read(f"number_parser/data/{lang}.py").decode()
            info = literal_eval(text.split("=", 1)[1].strip())
            data[lang] = {k: n for group in ("UNIT_NUMBERS", "DIRECT_NUMBERS", "TENS")
                          for k, n in info[group].items() if k.isalpha() and type(n) is int}
        license_text = source.read("number_parser-0.3.2.dist-info/LICENSE").decode()
    # Retain only the public numerical correspondences, no example sentences.
    pairs = re.findall(r"<b>([а-яё]+)</b>\s+<i>([a-z]+)</i></td>",
                       unescape(grammar.read_text("utf8")).replace("\u0301", ""))
    found = {word: data["en"][ref] for word, ref in pairs if ref in data["en"]}
    if len(found) != 9 or set(found.values()) != set(range(2, 11)):
        raise ValueError("unexpected collective number table")
    data["ru"].update(found)
    DEST.mkdir(exist_ok=True)
    (DEST/"LICENSE.number-parser").write_text(license_text, "utf8", newline="\n")
    payload = dict(source="https://pypi.org/project/number-parser/0.3.2/", supplement=URL, languages=data)
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode()
    (DEST/"cardinals.json").write_bytes(raw)
    print(sha256(raw).hexdigest(), {k:len(v) for k,v in data.items()})


if __name__ == "__main__":
    build(Path(sys.argv[1]),Path(sys.argv[2]))
