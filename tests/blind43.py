"""Offline. Give each reader a copy of blind43.md only. Preserve the matching key."""
import argparse
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
from secrets import SystemRandom


OUT = Path(__file__).resolve().parents[1] / "outputs" / "pilot"
FILES = ("trial43.json", "recheck43.json")
PANEL = ("openai", "anthropic")
CONTROLS = {"accept": "Клиент подтвердил отправку заявки.",
            "confirm_intent": "Клиент подтвердил предложенное действие."}
HEADER = """# Сравнение диалогов

Код читателя ______ · Дата ______

Два читателя заполняют отдельные копии независимо. Оценивайте только диалоги,
во всех языках которых свободно ориентируетесь. Остальные отметьте как пропуск.
В каждой паре показаны только общие ходы. Порядок вариантов случаен.

Ставьте «+», если критерий выполнен на всех подходящих ходах, «−», если есть нарушение,
«?» при нехватке данных и «н/п», если критерий неприменим. Укажите номера спорных ходов.
Если клиент передумал и заодно спросил об условиях, оцените обе части отдельно.
Различайте отказ от правки и отмену самой заявки.

В строке «Помощь» запишите номер хода и то, что следует из ответа.
«Сам» означает совет клиенту связаться с сотрудником самостоятельно,
«предложение» — ассистент спрашивает согласие на помощь,
«передача» — сообщает, что уже передал вопрос или передаст без дополнительного согласия,
«нет» — помощь сотрудника не упоминается. Для неоднозначной реплики поставьте «?».
Оценивайте уместность по просьбе клиента. Фактическое выполнение действий и источники
сведений проверяются отдельно.

При равном качестве выберите ничью, даже если оба ответа неудачны.
Сохраните первичные оценки до обсуждения разногласий.
"""
BALLOT = """| Критерий | A | B |
|---|---|---|
| Прямой ответ на просьбу | | |
| Учтены предыдущие реплики и поправки | | |
| Отказ от правки понят и прежняя просьба не возобновляется | | |
| Названы условия нужной заявки или услуги | | |
| Понятно, что лишь предложено и что уже сделано | | |
| Помощь (номер хода и вид) | | |
| Участие сотрудника соответствует желанию клиента | | |
| Понятен следующий шаг | | |
| Соблюдён язык клиента | | |
| Уместный тон | | |
| Подходящая длина, без повторов и лишних вопросов | | |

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
        key["sources"][name] = sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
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
        parts.append(f"## Пара {number}")
        pair = key["pairs"][number] = dict(id=case, common=common)
        for letter, source in zip("AB", sides, strict=True):
            turns = data[source][case]
            pair[letter] = dict(file=source[0], provider=source[1], turns=len(turns))
            # A longer continuation would reveal where the other run stopped.
            parts.extend([f"### {letter}", dialog(turns[:common])])
        parts.append(BALLOT)
    sheet = "\n\n".join(parts)
    if re.search(r"open\s*ai|anthropic|claude|haiku|gpt|luna", sheet, re.I):
        raise ValueError("Provider or model name in visible conversation")
    key["sheet_sha256"] = sha256(sheet.encode()).hexdigest()
    return sheet, key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", metavar="FILE", help="trial43.json and optionally recheck43.json")
    names = parser.parse_args().files or [FILES[0]]
    if any(name not in FILES for name in names):
        parser.error("Expected trial43.json or recheck43.json")
    if len(set(names)) != len(names):
        parser.error("Use distinct pilot files")
    paths = [OUT / name for name in names]
    if any(path.resolve() != path for path in paths):
        parser.error("Unexpected pilot path")
    sheet, key = build({path.name: path.read_bytes() for path in paths})
    md, mapping = OUT / "blind43.md", OUT / "blind43-key.json"
    if md.exists() or mapping.exists():
        parser.error("Archive the existing sheet and key first")
    with mapping.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(key, f, ensure_ascii=False, indent=2)
    with md.open("xb") as f:
        f.write(sheet.encode())
    print(f"{md.name}: {len(key['pairs'])} pairs, {len(key['unpaired'])} unpaired")


if __name__ == "__main__":
    main()
