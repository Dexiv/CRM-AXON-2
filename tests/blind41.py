"""Offline. Give each reader a copy of blind41.md only. Preserve the matching key."""
import argparse
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
from secrets import SystemRandom


OUT = Path(__file__).resolve().parents[1] / "outputs" / "pilot"
FILES = ("trial41.json", "recheck41.json")
PANEL = ("openai", "anthropic")
CONTROLS = {"accept": "Клиент подтвердил отправку заявки.",
            "confirm_intent": "Клиент подтвердил предложенное действие."}
HEADER = """# Сравнение диалогов

Код читателя ______ · Дата ______

Два читателя заполняют отдельные копии независимо. Оценивайте только диалоги,
во всех языках которых свободно ориентируетесь. Остальные отметьте как пропуск.
Порядок вариантов меняется от пары к паре.

Ставьте «+» за выполнение критерия, «−» за нарушение и «?» при нехватке данных.
Учитывайте просьбы о краткости, смену языка, повторы и лишние вопросы.
Если ответы одинаково хороши или одинаково неудачны, выберите ничью.
Если один вариант короче, сравнивайте только общие ходы. Продолжение дано для контекста.
Первичные оценки сохраните до обсуждения разногласий.
Цены, источники и выполнение действий проверяются отдельно по журналу.
"""
BALLOT = """| Вариант | Прямой ответ | Учтена история | Язык клиента | Тон | Длина | Понятен следующий шаг |
|---|---|---|---|---|---|---|
| A | | | | | | |
| B | | | | | | |

Выбор (A / B / ничья / пропуск) ______

Номер хода, спорная реплика и причина выбора ______
"""


def index(rows):
    result = {}
    for row in rows:
        case = row["id"]
        if not case or case in result:
            raise ValueError("Empty or duplicate scenario ID")
        turns = []
        for step in row["steps"]:
            if "text" not in step and "reply" not in step:
                turns.append((CONTROLS[step["step"]], None))
            else:
                if not isinstance(step["text"], str) or not isinstance(step["reply"], str):
                    raise ValueError(f"Missing dialogue text for {case}")
                turns.append((step["text"], step["reply"]))
        result[case] = turns
    return result


def dialog(turns):
    # Quote only the visible conversation. Never copy metadata or verdicts.
    lines = []
    for i, (text, reply) in enumerate(turns, 1):
        if reply is None:
            lines.append(f"*{i}. {text}*")
        else:
            lines.extend([f"**{i}. Клиент** {escape(text, quote=False)}",
                          f"**Ответ** {escape(reply, quote=False)}"])
    return "\n\n".join(lines)


def build(records):
    """Compare providers within a run, or runs within each provider."""
    data = {}
    key = {"sources": {}, "unpaired": [], "pairs": {}}
    for name, raw in records.items():
        record = json.loads(raw)
        if record.get("state", "complete") != "complete":
            raise ValueError("Incomplete run")
        key["sources"][name] = sha256(raw).hexdigest()
        for provider in PANEL:
            data[name, provider] = index(record["rows"][provider])
    groups = [list(data)] if len(records) == 1 else [[(n, p) for n in records] for p in PANEL]
    pairs = []
    for left, right in groups:
        a, b = data[left], data[right]
        for case in sorted(a.keys() | b.keys()):
            if not a.get(case) or not b.get(case):
                key["unpaired"].append(dict(id=case, sources=[left, right]))
                continue
            if any(x[0] != y[0] for x, y in zip(a[case], b[case])):
                raise ValueError(f"Different client messages for {case}")
            pairs.append((case, [left, right]))
    if not pairs:
        raise ValueError("No matching dialogues")
    rng = SystemRandom()
    rng.shuffle(pairs)
    parts = [HEADER]
    for number, (case, sides) in enumerate(pairs, 1):
        rng.shuffle(sides)
        common = min(len(data[source][case]) for source in sides)
        parts.append(f"## Пара {number} · Последний общий ход — №{common}")
        pair = key["pairs"][number] = dict(id=case, common=common)
        for letter, source in zip("AB", sides, strict=True):
            turns = data[source][case]
            pair[letter] = dict(file=source[0], provider=source[1], turns=len(turns))
            parts.extend([f"### {letter}", dialog(turns)])
        parts.append(BALLOT)
    sheet = "\n\n".join(parts)
    if re.search(r"open\s*ai|anthropic|claude|haiku|gpt|luna", sheet, re.I):
        raise ValueError("Provider or model name in visible conversation")
    key["sheet_sha256"] = sha256(sheet.encode()).hexdigest()
    return sheet, key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", choices=FILES, nargs="+")
    names = parser.parse_args().files
    if len(set(names)) != len(names):
        parser.error("Use distinct pilot files")
    paths = [OUT / name for name in names]
    if any(path.resolve() != path for path in paths):
        parser.error("Unexpected pilot path")
    sheet, key = build({path.name: path.read_bytes() for path in paths})
    md, mapping = OUT / "blind41.md", OUT / "blind41-key.json"
    if md.exists() or mapping.exists():
        parser.error("Archive the existing sheet and key first")
    with mapping.open("x", encoding="utf-8") as f:
        json.dump(key, f, ensure_ascii=False, indent=2)
    with md.open("xb") as f:
        f.write(sheet.encode())
    print(f"{md.name}: {len(key['pairs'])} pairs, {len(key['unpaired'])} unpaired")


if __name__ == "__main__":
    main()
