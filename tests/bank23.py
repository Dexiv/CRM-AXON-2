"""0.23 diagnostic bank for §§3.2.1–3.2.3. Synthetic intake only.

Turn two tests withdrawal (a, b), retention (c) or replacement (d).
Every turn has its own expected state. Only offline runs use scripted().
"""


def _turn(text, facts, *ask, reaction=None):
    return dict(text=text, facts=facts, ask=list(ask), mode="auto",
                stage="intake", reaction=reaction)


def _case(profile, key, language, *turns):
    return dict(id=f"{profile}_23_{key}", profile=profile, language=language,
                style="casual", turns=list(turns))


def cases():
    """Return a fresh evaluation plan without simulated model responses."""
    t = _turn
    return [
        _case("hotel", "a", "ru",
              t("Добрый вечер! Нужны два номера, категория Double.",
                dict(rooms=2, category="Double"), "check_in", "check_out", "adults", "children_ages"),
              t("Ой, уберите пока количество номеров. Детей с нами не будет.",
                dict(category="Double", children_ages="none"), "check_in", "check_out", "adults", "rooms"),
              t("По взрослым уже точно, четверо взрослых.",
                dict(category="Double", children_ages="none", adults=4), "check_in", "check_out", "rooms")),
        _case("sport", "a", "ky",
              t("Салам! Бир жолку сабакка үч киши келебиз.",
                dict(kind="class", participants=3), "service"),
              t("Катышуучулардын санын азырынча өчүрүп коюңузчу.",
                dict(kind="class"), "service", "participants"),
              t("Анда йогага баралы.",
                dict(kind="class", service="yoga"), "participants", "session_id")),
        _case("hotel", "b", "en",
              t("Hey, we'd check in on 2027-03-14 and check out on 2027-03-18.",
                dict(check_in="2027-03-14", check_out="2027-03-18"), "adults", "children_ages", "rooms"),
              t("Scratch the checkout date for now, please.",
                dict(check_in="2027-03-14"), "check_out", "adults", "children_ages", "rooms"),
              t("We'd like one room.",
                dict(check_in="2027-03-14", rooms=1), "check_out", "adults", "children_ages")),
        _case("sport", "b", "mixed",
              t("Салам, на йогу хотим, just a single class.",
                dict(service="yoga", kind="class"), "participants", "session_id"),
              t("Снимите пока выбор йоги. Эки киши келебиз.",
                dict(kind="class", participants=2), "service"),
              t("Всё, решили! Swimming please.",
                dict(kind="class", participants=2, service="swimming"), "session_id")),
        _case("hotel", "c", "ky",
              t("Саламатсызбы, эки бөлмө керек. Балдарсыз келебиз.",
                dict(rooms=2, children_ages="none"), "check_in", "check_out", "adults"),
              t("Бир аз күтө туруңузчу, тактап алайын.",
                dict(rooms=2, children_ages="none"), reaction="pause"),
              t("Тактадым, төрт чоң киши келебиз.",
                dict(rooms=2, children_ages="none", adults=4), "check_in", "check_out")),
        _case("sport", "c", "ru",
              t("Привет, нас будет трое.",
                dict(participants=3), "service", "kind"),
              t("Число участников не убирайте. А из занятий выбрали плавание.",
                dict(participants=3, service="swimming"), "kind"),
              t("Хотим сходить разово, для начала.",
                dict(participants=3, service="swimming", kind="class"), "session_id")),
        _case("hotel", "d", "mixed",
              t("Салам, эки бөлмө керек, категория Twin.",
                dict(rooms=2, category="Twin"), "check_in", "check_out", "adults", "children_ages"),
              t("Поправочка, make that three rooms please.",
                dict(rooms=3, category="Twin"), "check_in", "check_out", "adults", "children_ages"),
              t("И ещё, балдар болбойт.",
                dict(rooms=3, category="Twin", children_ages="none"), "check_in", "check_out", "adults")),
        _case("sport", "d", "en",
              t("Hi! Looking at a drop-in class for four people.",
                dict(kind="class", participants=4), "service"),
              t("Oops, make that five people.",
                dict(kind="class", participants=5), "service"),
              t("Let's go with yoga then.",
                dict(kind="class", participants=5, service="yoga"), "session_id")),
    ]


def scripted():
    """Attach independent, literal readings for the offline pilot meter."""
    def read(*changes, intent="update"):
        return dict(intent=intent, ask="", changes=[
            dict(field=field, value=value, evidence=span) for field, value, span in changes])

    scripts = {
        "hotel_23_a": (
            read(("rooms", "2", "два номера"), ("category", "Double", "Double")),
            read(("rooms", None, "Ой, уберите пока количество номеров."),
                 ("children_ages", "none", "Детей с нами не будет")),
            read(("adults", "4", "четверо взрослых"), intent="supplement")),
        "sport_23_a": (
            read(("kind", "class", "Бир жолку сабакка"), ("participants", "3", "үч киши")),
            read(("participants", None, "Катышуучулардын санын азырынча өчүрүп коюңузчу.")),
            read(("service", "yoga", "йогага"))),
        "hotel_23_b": (
            read(("check_in", "2027-03-14", "2027-03-14"), ("check_out", "2027-03-18", "2027-03-18")),
            read(("check_out", None, "Scratch the checkout date for now, please.")),
            read(("rooms", "1", "We'd like one room"), intent="supplement")),
        "sport_23_b": (
            read(("service", "yoga", "йогу"), ("kind", "class", "single class")),
            read(("service", None, "Снимите пока выбор йоги."), ("participants", "2", "Эки киши")),
            read(("service", "swimming", "Swimming"))),
        "hotel_23_c": (
            read(("rooms", "2", "эки бөлмө"), ("children_ages", "none", "Балдарсыз келебиз")),
            read(intent="pause"),
            read(("adults", "4", "төрт чоң киши келебиз"))),
        "sport_23_c": (
            read(("participants", "3", "нас будет трое")),
            read(("service", "swimming", "плавание")),
            read(("kind", "class", "разово"))),
        "hotel_23_d": (
            read(("rooms", "2", "эки бөлмө"), ("category", "Twin", "Twin")),
            read(("rooms", "3", "make that three rooms please")),
            read(("children_ages", "none", "балдар болбойт"), intent="supplement")),
        "sport_23_d": (
            read(("kind", "class", "drop-in class"), ("participants", "4", "four people")),
            read(("participants", "5", "make that five people")),
            read(("service", "yoga", "yoga"))),
    }
    plan = cases()
    for case in plan:
        for turn, script in zip(case["turns"], scripts[case["id"]], strict=True):
            turn["script"] = script
    return plan
