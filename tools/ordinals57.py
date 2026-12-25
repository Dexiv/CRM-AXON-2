"""Extract English ordinal correspondences from the already pinned number-parser wheel."""
import ast
import json
from hashlib import sha256
from pathlib import Path
import sys
from zipfile import ZipFile

from tools.cardinals50 import WHEEL, DEST


def build(wheel):
    if sha256(wheel.read_bytes()).hexdigest() != WHEEL:
        raise ValueError("unexpected number-parser wheel")
    with ZipFile(wheel) as archive:
        tree = ast.parse(archive.read("number_parser/parser.py").decode())
    direct, = [ast.literal_eval(n.value) for n in ast.walk(tree) if isinstance(n, ast.Assign)
               and any(getattr(t, "id", None) == "CARDINAL_DIRECT_NUMBERS" for t in n.targets)]
    english = json.loads((DEST / "cardinals.json").read_bytes())["languages"]["en"]
    irregular = {word: ordinal for ordinal,word in direct.items()}
    # Only unit positions of the bounded notebook are needed.
    ranks = {irregular.get(word, word+"th"): n for word,n in english.items() if 1 <= n <= 9}
    if set(ranks.values()) != set(range(1,10)):
        raise ValueError("missing unit ordinal")
    data = dict(wheel_sha256=WHEEL, language="en", positions=ranks)
    raw = (json.dumps(data, sort_keys=True, indent=2)+"\n").encode()
    (DEST / "ordinals.json").write_bytes(raw)
    print(sha256(raw).hexdigest())


if __name__ == "__main__":
    build(Path(sys.argv[1]))
