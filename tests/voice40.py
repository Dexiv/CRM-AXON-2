"""Offline HTTP regression after the two measured panels. Never calls a provider."""
import sys
import json
from unittest.mock import patch

import stage40 as base
import recheck40 as follow
from stage40 import require

OWN = "Выдают ли на месте, точно не подскажу. Лучше заранее уточнить, можно ли со своим."
FEE = "Срок отмены без штрафа лучше уточнить у коллег. Точную дату и сумму возможного штрафа я не знаю."


def bank():
    original = follow.initial_bank()
    original[0]["turns"][0][1:] = ["missing:ru:own", OWN]
    original[1]["turns"][0][2] = FEE
    original[2]["turns"][0][2] = "I’m not sure. A member of our team can help you check."
    original[3]["turns"][0][1:] = ["missing:ky:own",
        "Бизде берилер-берилбесин так айта албайм. Өзүңүздүкүн алып келсе болорун алдын ала тактап алыңыз."]
    for spec in original:
        if spec["id"] == "sport_40_aside":
            spec.update(ref="missing:ru:own", contains=OWN)
    extra = [
        dict(id="hotel_style_shift", profile="hotel", turns=[
            ["А тиш пастасын өзүбүз ала келелиби?", "missing:ky:own",
             "Бизде берилер-берилбесин так айта албайм. Өзүңүздүкүн алып келсе болорун алдын ала тактап алыңыз."],
            ["А парковка крытая? Очень коротко, пожалуйста.", "missing:ru:brief", "Точно не знаю."],
            ["I'm worried about the noise. Is there building work next door?", "missing:en:concern",
             "I understand why you’d want to know in advance. I’m not sure, so it’s worth checking with the team."]]),
        dict(id="sport_permission", profile="sport", turns=[
            ["Разрешено ли приносить свой фен?", "missing:ru", "Точно не подскажу. Лучше уточнить у коллег."],
            ["А если коротко, прокат есть?", "missing:ru:brief", "Точно не знаю."]]),
        dict(id="sport_own_en", profile="sport", turns=[
            ["Do you provide a towel or should I bring my own?", "missing:en:own",
             "I’m not sure whether we provide one. It’s worth checking whether you can bring your own before you come."]])]
    rows = original + follow.cases()[-2:] + extra
    expected = {
        ("hotel_40_versions",0): "На 5 000 KGS дороже. В заявке №1 было 10 000 KGS, а в черновике №2 выходит 15 000 KGS.",
        ("hotel_40_versions",2): "По черновику №2 выходит 15 000 KGS.",
        ("hotel_40_decrease",0): "На 5 000 KGS дешевле. В заявке №1 было 10 000 KGS, а в черновике №2 выходит 5 000 KGS.",
        ("sport_40_versions",0): "По черновику №2 выходит 12 000 KGS.",
        ("sport_40_versions",1): "На 3 000 KGS дороже. В заявке №1 было 9 000 KGS, а в черновике №2 выходит 12 000 KGS.",
        ("sport_40_reverse",1): "На 3 000 KGS дешевле. В заявке №1 было 9 000 KGS, а в черновике №2 выходит 6 000 KGS.",
        ("sport_40_reverse",2): "По черновику №2 выходит 6 000 KGS.",
        ("hotel_40_preview",0): "Предварительно выходит 20 000 KGS. Это на 10 000 KGS больше, чем в заявке №1. Выезд — 2027-03-09.",
        ("sport_40_preview",0): "Предварительно выходит 15 000 KGS. Это на 6 000 KGS больше, чем в заявке №1. Число участников — 5.",
        ("sport_40_one_more",0): "Предварительно выходит 12 000 KGS. Это на 3 000 KGS больше, чем в заявке №1. Число участников — 4.",
    }
    by_id = {case["id"]:case for case in rows}
    for (name, index), text in expected.items():
        by_id[name]["turns"][index][2] = "Демо. " + text
    return rows


def summarize(record, plan, results):
    return dict(mode="offline", code=plan["code"], profiles=plan["profiles"], bank=plan["bank"],
                script=base.pilot.file_hash(base.FOLDER/"voice40.py"),
                external_calls=0, results=results,
                dialogues={name: {row["id"]: [
                    {"text":s["text"],"reply":s["reply"]} for s in row["steps"] if "reply" in s]
                    for row in rows} for name,rows in record["rows"].items()})


if __name__ == "__main__":
    require(sys.argv[1:] in ([],["--record"]), "offline only")
    check_original = base.check

    def check(record, plan, live):
        results = check_original(record, plan, live)
        require(not live and all(r["passed"] == len(bank()) for r in results.values()), str(results))
        if sys.argv[1:]:
            path = base.OUT/"voice40.json"
            summary = summarize(record, plan, results)
            if path.exists():
                require(summary == json.loads(path.read_bytes()),"offline record changed")
            else:
                base.write_new(path,summary)
        return results

    with patch.multiple(base, items=bank, check=check):
        base.run("")

