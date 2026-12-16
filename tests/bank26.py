"""AXON 0.26, §§3.2.1–5. Frozen synthetic consultation and escalation cases.

Each consultation names a public choice field, without authorizing a choice.
Its expected state includes any separate fact the client gave in that turn.
The final handoff controls must preserve the prior request without modifying it.
"""


def _turn(text, facts, *ask, consult=None, staff=False):
    turn = dict(text=text, facts=dict(facts), ask=list(ask), stage="intake",
                mode="waiting" if staff else "auto", reaction=None)
    if consult:
        turn["consult"] = consult
    return turn


def _case(profile, key, language, *turns):
    return dict(id=f"{profile}_26_{key}", profile=profile, language=language,
                style="casual", turns=list(turns))


def cases():
    """No model responses, explanatory labels or suggested extra questions."""
    t = _turn
    dates = ("check_in", "check_out")
    stay = dict(check_in="2027-08-04", check_out="2027-08-07")
    return [
        _case("hotel", "a", "ky",
              t("Саламатсызбы, бизге эки бөлмө керек.",
                dict(rooms=2), *dates, "adults", "children_ages"),
              t("Twin менен Double бөлмөлөрүнүн айырмасы эмнеде?",
                dict(rooms=2), consult="category"),
              t("Анда Twin тандайбыз.",
                dict(rooms=2, category="Twin"), *dates, "adults", "children_ages")),
        _case("sport", "a", "ky",
              t("Салам, үч киши келебиз.",
                dict(participants=3), "service", "kind"),
              t("Сууда сүзүү менен йоганы салыштырып бересизби?",
                dict(participants=3), consult="service"),
              t("Сууда сүзүүнү тандадык.",
                dict(participants=3, service="swimming"), "kind")),
        _case("hotel", "b", "en",
              t("Hello, we're two adults.",
                dict(adults=2), *dates, "rooms", "children_ages"),
              t("Still deciding. How does the Family room compare with the Double?",
                dict(adults=2), consult="category"),
              t("Double, please.",
                dict(adults=2, category="Double"), *dates, "rooms", "children_ages")),
        _case("sport", "b", "en",
              t("Hi, I'd like to try yoga.",
                dict(service="yoga"), "kind", "participants"),
              t("Could you explain the difference between a single class and a membership?",
                dict(service="yoga"), consult="kind"),
              t("I'll go with the membership.",
                dict(service="yoga", kind="membership"), "participants")),
        _case("hotel", "c", "mixed",
              t("Добрый день! Заезд 2027-08-04, выезд 2027-08-07.",
                stay, "rooms", "adults", "children_ages"),
              t("Three adults. А чем отличаются Family и Twin?",
                dict(stay, adults=3), consult="category"),
              t("Макул, выбираем Family.",
                dict(stay, adults=3, category="Family"), "rooms", "children_ages")),
        _case("sport", "c", "mixed",
              t("Hi, нам нужно разовое посещение.",
                dict(kind="class"), "service", "participants"),
              t("Эки киши келебиз. Помогите сравнить йогу и плавание.",
                dict(kind="class", participants=2), consult="service"),
              t("Йогу, please.",
                dict(kind="class", participants=2, service="yoga"), "session_id")),
        _case("hotel", "d", "ru",
              t("Здравствуйте! Будет один номер.",
                dict(rooms=1), *dates, "adults", "children_ages"),
              t("Взрослых двое.",
                dict(rooms=1, adults=2), *dates, "children_ages"),
              t("Насчёт Twin хочу поговорить с администратором, соедините меня с ним.",
                dict(rooms=1, adults=2), staff=True)),
        _case("sport", "d", "ru",
              t("Добрый день, хочу на плавание.",
                dict(service="swimming"), "kind", "participants"),
              t("Участников будет четверо.",
                dict(service="swimming", participants=4), "kind"),
              t("Соедините с сотрудником, пожалуйста. С ним хочу обсудить абонемент.",
                dict(service="swimming", participants=4), staff=True)),
    ]


def scripted():
    """Independent ideal readings for deterministic replay only."""
    def read(*changes, intent="update", ask=""):
        return dict(intent=intent, ask=ask, changes=[
            dict(field=key, value=value, evidence=span) for key, value, span in changes])

    scripts = {
        "hotel_26_a": (
            read(("rooms", "2", "бизге эки бөлмө керек")),
            read(intent="consult", ask="category"),
            read(("category", "Twin", "Twin"))),
        "sport_26_a": (
            read(("participants", "3", "үч киши келебиз")),
            read(intent="consult", ask="service"),
            read(("service", "swimming", "Сууда сүзүүнү"))),
        "hotel_26_b": (
            read(("adults", "2", "we're two adults")),
            read(intent="consult", ask="category"),
            read(("category", "Double", "Double"))),
        "sport_26_b": (
            read(("service", "yoga", "yoga")),
            read(intent="consult", ask="kind"),
            read(("kind", "membership", "membership"))),
        "hotel_26_c": (
            read(("check_in", "2027-08-04", "2027-08-04"), ("check_out", "2027-08-07", "2027-08-07")),
            read(("adults", "3", "Three adults"), intent="consult", ask="category"),
            read(("category", "Family", "Family"))),
        "sport_26_c": (
            read(("kind", "class", "разовое посещение")),
            read(("participants", "2", "Эки киши келебиз"), intent="consult", ask="service"),
            read(("service", "yoga", "Йогу"))),
        "hotel_26_d": (
            read(("rooms", "1", "Будет один номер")),
            read(("adults", "2", "Взрослых двое")),
            read(intent="handoff")),
        "sport_26_d": (
            read(("service", "swimming", "плавание")),
            read(("participants", "4", "Участников будет четверо")),
            read(intent="handoff")),
    }
    rows = cases()
    for case in rows:
        for turn, script in zip(case["turns"], scripts[case["id"]], strict=True):
            turn["script"] = script
    return rows
