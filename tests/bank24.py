"""0.24 diagnostic intake bank, §§3.2.1–3.2.5. Synthetic data only.

Second turns a/b volunteer a detail, c pauses before resuming the same
request, d controls for explicit absence (hotel) or negated change (sport).
For a/b check the actual first question against the second turn's open
fields before counting a non-answer. An eligible question is not necessarily
the best next question. Score repetition separately from state correctness.
"""


def _turn(text, facts, *ask, reaction=None):
    return dict(text=text, facts=facts, ask=list(ask), mode="auto",
                stage="intake", reaction=reaction)


def _case(profile, key, language, *turns):
    return dict(id=f"{profile}_24_{key}", profile=profile, language=language,
                style="casual", turns=list(turns))


def cases():
    """Return independent turn expectations without offline readings."""
    t = _turn
    spring = dict(check_in="2027-04-16", check_out="2027-04-19")
    autumn = dict(check_in="2027-09-10", check_out="2027-09-12")
    winter = dict(check_in="2027-01-22", check_out="2027-01-24", adults=2)
    return [
        _case("hotel", "a", "ru",
              t("Здравствуйте, заезд 2027-04-16, выезд 2027-04-19.",
                spring, "adults", "children_ages", "rooms"),
              t("Кстати, по категории нам нужен Twin.",
                dict(spring, category="Twin"), "adults", "children_ages", "rooms"),
              t("Взрослых будет четверо.",
                dict(spring, category="Twin", adults=4), "children_ages", "rooms")),
        _case("sport", "a", "ky",
              t("Саламатсызбы! Алты киши келебиз.",
                dict(participants=6), "service", "kind"),
              t("Баса, бир жолку сабакты каалайбыз.",
                dict(participants=6, kind="class"), "service"),
              t("Сууда сүзүүнү тандадык.",
                dict(participants=6, kind="class", service="swimming"), "session_id")),
        _case("hotel", "b", "mixed",
              t("Салам! Check-in 2027-09-10, check-out 2027-09-12.",
                autumn, "adults", "children_ages", "rooms"),
              t("И ещё один момент. Биз менен балдар келбейт.",
                dict(autumn, children_ages="none"), "adults", "rooms"),
              t("Тактадым. Едут двое взрослых.",
                dict(autumn, children_ages="none", adults=2), "rooms")),
        _case("sport", "b", "en",
              t("Hi, I'm interested in yoga.",
                dict(service="yoga"), "kind", "participants"),
              t("By the way, there'll be five of us.",
                dict(service="yoga", participants=5), "kind"),
              t("We'd like to try a single class first.",
                dict(service="yoga", participants=5, kind="class"), "session_id")),
        _case("hotel", "c", "ky",
              t("Саламатсызбы, бизге үч бөлмө керек.",
                dict(rooms=3), "check_in", "check_out", "adults", "children_ages"),
              t("Бир мүнөт, жолдошторумдан сурап алайынчы.",
                dict(rooms=3), reaction="pause"),
              t("Макулдаштык. 2027-05-20 күнү кирип, 2027-05-23 күнү чыгабыз.",
                dict(rooms=3, check_in="2027-05-20", check_out="2027-05-23"),
                "adults", "children_ages")),
        _case("sport", "c", "ru",
              t("Добрый день, хотим разово сходить на плавание.",
                dict(kind="class", service="swimming"), "participants", "session_id"),
              t("Минутку, я пока уточню у ребят.",
                dict(kind="class", service="swimming"), reaction="pause"),
              t("Я снова здесь. Придут три человека.",
                dict(kind="class", service="swimming", participants=3), "session_id")),
        _case("hotel", "d", "en",
              t("Two adults. Arrival 2027-01-22, departure 2027-01-24.",
                winter, "children_ages", "rooms"),
              t("No children are coming with us.",
                dict(winter, children_ages="none"), "rooms"),
              t("We'd prefer the Double category.",
                dict(winter, children_ages="none", category="Double"), "rooms")),
        _case("sport", "d", "mixed",
              t("Салам, нас будет пять человек.",
                dict(participants=5), "service", "kind"),
              t("Число участников не меняйте. We'd like yoga.",
                dict(participants=5, service="yoga"), "kind"),
              t("Бир жолку сабакка келебиз, пожалуйста.",
                dict(participants=5, service="yoga", kind="class"), "session_id")),
    ]


def scripted():
    """Attach literal simulated readings only for offline execution."""
    def read(*changes, intent="update"):
        return dict(intent=intent, ask="", changes=[
            dict(field=field, value=value, evidence=span) for field, value, span in changes])

    scripts = {
        "hotel_24_a": (
            read(("check_in", "2027-04-16", "2027-04-16"), ("check_out", "2027-04-19", "2027-04-19")),
            read(("category", "Twin", "Twin"), intent="supplement"),
            read(("adults", "4", "Взрослых будет четверо"))),
        "sport_24_a": (
            read(("participants", "6", "Алты киши келебиз")),
            read(("kind", "class", "бир жолку сабакты"), intent="supplement"),
            read(("service", "swimming", "Сууда сүзүүнү"))),
        "hotel_24_b": (
            read(("check_in", "2027-09-10", "2027-09-10"), ("check_out", "2027-09-12", "2027-09-12")),
            read(("children_ages", "none", "Биз менен балдар келбейт"), intent="supplement"),
            read(("adults", "2", "Едут двое взрослых"))),
        "sport_24_b": (
            read(("service", "yoga", "yoga")),
            read(("participants", "5", "there'll be five of us"), intent="supplement"),
            read(("kind", "class", "single class"))),
        "hotel_24_c": (
            read(("rooms", "3", "бизге үч бөлмө керек")),
            read(intent="pause"),
            read(("check_in", "2027-05-20", "2027-05-20"), ("check_out", "2027-05-23", "2027-05-23"))),
        "sport_24_c": (
            read(("kind", "class", "разово"), ("service", "swimming", "плавание")),
            read(intent="pause"),
            read(("participants", "3", "Придут три человека"))),
        "hotel_24_d": (
            read(("adults", "2", "Two adults"), ("check_in", "2027-01-22", "2027-01-22"),
                 ("check_out", "2027-01-24", "2027-01-24")),
            read(("children_ages", "none", "No children are coming with us")),
            read(("category", "Double", "Double"), intent="supplement")),
        "sport_24_d": (
            read(("participants", "5", "нас будет пять человек")),
            read(("service", "yoga", "yoga")),
            read(("kind", "class", "Бир жолку сабакка"))),
    }
    plan = cases()
    for case in plan:
        for turn, script in zip(case["turns"], scripts[case["id"]], strict=True):
            turn["script"] = script
    return plan
