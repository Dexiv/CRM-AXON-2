"""Two synthetic development dialogues for 14 December 2026 in Bishkek."""
from stage46 import ask, intake, prior


def extra_cases():
    def period(text, token, evidence, dates, *other, delay=0):
        changes = [dict(field="check_in", value=token, evidence=evidence)]
        changes.extend(dict(field=k, value=v, evidence=q) for k, v, q in other)
        return dict(text=text, facts={"category": "Twin"}, missing=["check_in"],
                    must=dates, delay=delay, script=dict(intent="update", ask="", changes=changes))

    # The same Saturday answer would select 19 December if the objection were lost.
    arrival = dict(category="Twin", check_in="2026-12-26", check_out="2026-12-28")
    dates = dict(text="В субботу заедем, на две ночи.", facts=arrival, delay=2400,
                 missing=["rooms", "adults", "children_ages"], must=[],
                 script=dict(intent="update", ask="", changes=[
                     dict(field="check_in", value="@P6", evidence="В субботу"),
                     dict(field="check_out", value="@N2", evidence="две ночи")]))
    guests = intake("Один номер, двое взрослых, без детей. Сколько за всё?",
                    dict(arrival, rooms=1, adults=2, children_ages="none"), [],
                    ("rooms", "Один номер"), ("adults", "двое взрослых"),
                    ("children_ages", "без детей"))
    hotel = dict(id="hotel_47_switch", profile="hotel", kind="short", rate="rate-a",
                 unit=5000, quantity=2, new=0, patch={}, question=None, recover=None, edit=None,
                 turns=[
                     period("Hi! На этих выходных есть Twin?", "@weekend0", "На этих выходных",
                            ["19.12.2026", "20.12.2026"], ("category", "Twin", "Twin")),
                     period("Ой, нет, я же работаю. Can we do next weekend instead?",
                            "@weekend1", "next weekend", ["26.12.2026", "27.12.2026"], delay=180),
                     dates, dict(guests, must=[]),
                 ])

    sport = prior.scenarios()[1]
    first, second = sport["turns"]
    sport.update(
        id="sport_47_correct", kind="sport",
        turns=[
            intake("Привет! На йогу вдвоём можно?", first["facts"], ["kind"],
                   ("service", "йогу"), ("participants", "вдвоём")),
            intake("Разовое занятие, вот код из расписания — slot-1. Сколько с нас?",
                   second["facts"], [], ("kind", "Разовое занятие"), ("session_id", "slot-1"),
                   delay=900),
        ],
        question=ask("Забыла, какая сумма в заявке за двоих?", "consult", "total:1", "ru"),
        edit=ask("Ой, я не всех посчитала. Исправьте, пожалуйста, нас четверо. Занятие то же.",
                 "change", "1", "ru", edit=("participants", "4")),
    )
    return [hotel, sport]
