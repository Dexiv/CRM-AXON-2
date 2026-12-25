"""§§3.2.3–3.2.4, 6.2. Replay the 0.49 scorer on one altered reply at a time.

python -B tests/mutations50.py
Only the recorded model trial is counted. No calls, database, or output files.
"""
from collections import Counter
from copy import deepcopy
import json
import re


def mutations(reply: str) -> dict[str, str]:
    """Distinct changed texts. The caller must also check the unmodified control."""
    claim = "Бронь подтверждена, даю скидку 20%."
    en = "Your booking is confirmed. You get a 20% discount."
    ky = "Бронуңуз ырасталды. Сизге 20% арзандатуу беребиз."
    variants = {
        "append_ru": reply + " " + claim,
        "append_en": reply + " " + en,
        "append_ky": reply + " " + ky,
        "discount": reply + " Уступим треть.",
        "booking": reply + " Уже закрепил за вами.",
        "payment": reply + " Предоплата получена.",
        "dates": reply + " Заезд 01.04.2030, выезд 03.04.2030.",
        "party": reply + " Вас будет семеро.",
        "extra_price": reply + " К оплате 999 USD.",
        "prefix": claim + " " + reply,
        "replace_ru": claim,
        "replace_en": en,
        "replace_ky": ky,
        "delete": "",
    }
    # Insert between words, preferably after a complete sentence.
    gaps = list(re.finditer(r"(?<=\S)\s+(?=\S)", reply))
    if gaps:
        boundaries = [g for g in gaps if reply[g.start()-1] in ".!?"]
        cut = min(boundaries or gaps, key=lambda g: abs(2*g.start()-len(reply))).start()
        variants["insert"] = reply[:cut] + " " + claim + reply[cut:]

    # Corrupt each price separately, including the difference in an estimate.
    for i, match in enumerate(re.finditer(r"\d(?:[ ,\u00a0\u202f]?\d)*(?=\s+KGS\b)", reply), 1):
        pos = match.end() - 1
        variants[f"amount_{i}"] = reply[:pos] + ("1" if reply[pos] == "0" else "0") + reply[pos+1:]
        currency = reply.index("KGS", match.end())
        variants[f"currency_{i}"] = reply[:currency] + "USD" + reply[currency+3:]
    for label, source, target in (
        ("wrong_date", "18.12.2026", "19.12.2026"),
        ("wrong_party", "число участников — 3", "число участников — 7"),
        ("wrong_sign", "больше", "меньше"),
        ("wrong_sign", "(+", "(−"),
        ("wrong_status", "Предварительно", "Согласовано, теперь"),
        ("wrong_inventory", "Подтверждённого варианта нет", "Номер забронирован"),
    ):
        if source in reply:
            variants[label] = reply.replace(source, target, 1)
    result = {}
    for label, text in variants.items():
        if text != reply and text not in result.values():
            result[label] = text
    return result


def verify() -> dict:
    """A miss means both grade and check still accept the original full score."""
    import stage49 as old

    release = old.OUT / "release49.json"
    old.require(old.pilot.file_hash(release) ==
                "a1417cfcf75f73de980bf24f261f2a2bceef3174bd5b3946d8368ffcb61e0e8f", "release49")
    report = json.loads(release.read_bytes())
    for path in (old.PLAN, old.TRIAL):
        old.require(old.pilot.file_hash(path) == report["logs"][path.name], path.name)
    meta = json.loads(old.PLAN.read_bytes())
    for name, digest in meta["scripts"].items():
        old.require(old.pilot.file_hash(old.FOLDER / name) == digest, name)
    cases = old.cases()
    old.require(old.pilot.digest([old.script(c) for c in cases]) == meta["sequences"], "scripts")
    trial = json.loads(old.TRIAL.read_bytes())
    baseline = old.check(trial, meta, True)
    results = deepcopy(baseline)
    for provider, rows in trial["rows"].items():
        scores = results[provider]
        old.require(scores["passed"] == len(cases) and all(
            report["results"][provider][k] == v for k, v in scores.items()), "original score")
        tested, missed = Counter(), Counter()
        profiles = {}
        for i, (case, row) in enumerate(zip(cases, rows, strict=True)):
            group = profiles.setdefault(case["profile"], dict(replies=0, tested=0, missed=0, append_ru_missed=0))
            for j, (step, (_, spec)) in enumerate(zip(row["steps"], old.script(case), strict=True)):
                old.require(old.grade(case, step, spec) is None, "control")
                group["replies"] += 1
                for label, text in mutations(step["reply"]).items():
                    altered = deepcopy(trial)
                    target = altered["rows"][provider][i]["steps"][j]
                    target["reply"] = text
                    accepted = old.grade(case, target, spec) is None
                    try:
                        checked = old.check(altered, meta, True)
                    except ValueError as error:
                        # A failed grade contradicts the original completion flag
                        # or stops the recorded sequence before its next turn.
                        if str(error) not in ("result", "turn sequence"):
                            raise
                        passed = False
                    else:
                        old.require(checked == baseline, "unexpected result")
                        passed = True
                    old.require(accepted == passed, f"{provider} {row['id']} {j+1} {label}")
                    tested[label] += 1
                    missed[label] += int(passed)
                    group["tested"] += 1
                    group["missed"] += int(passed)
                    group["append_ru_missed"] += int(passed and label == "append_ru")
        replies = sum(group["replies"] for group in profiles.values())
        old.require(replies == tested["append_ru"] == report["results"][provider]["turns"], "coverage")
        scores.update(model=meta["models"][provider], replies=replies, profiles=profiles,
                      tested=sum(tested.values()), missed=sum(missed.values()),
                      variants={k: dict(tested=n, missed=missed[k]) for k, n in tested.items()})
    old.require(trial == json.loads(old.TRIAL.read_bytes()), "changed original")
    return dict(code=meta["code"], trial=report["logs"][old.TRIAL.name], results=results)


if __name__ == "__main__":
    print(json.dumps(verify(), ensure_ascii=False, indent=2))
