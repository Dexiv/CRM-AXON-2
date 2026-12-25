"""Write a new anonymous comparison of common turns. Never overwrite a reader's sheet."""
import json
from blind43 import OUT, build


def main():
    trial = OUT / "trial44.json"
    sheet, key = build({trial.name:trial.read_bytes()})
    with (OUT/"blind44-key.json").open("x", encoding="utf-8") as f:
        json.dump(key, f, ensure_ascii=False, indent=2)
    with (OUT/"blind44.md").open("xb") as f:
        f.write(sheet.encode())
    print(len(key["pairs"]), "pairs")


if __name__=="__main__":
    main()
