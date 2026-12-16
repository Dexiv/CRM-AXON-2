"""AXON 0.25, §§3.2.1–3.2.5. Synthetic multilingual intake diagnostics.

a: short Kyrgyz utterances, b: volunteered details across languages,
c: an unknown age vs an explicit absence, and a count to leave alone,
d: keep an option while adding an unrelated fact vs actually revising it.
The oracle checks the whole cumulative state, including facts that must stay
unknown. It allows any outstanding public question within the current step.
"""


def _turn(text, facts, *ask):
    return dict(text=text, facts=facts, ask=list(ask), mode="auto",
                stage="intake", reaction=None)


def _case(profile, key, language, *turns):
    return dict(id=f"{profile}_25_{key}", profile=profile, language=language,
                style="casual", turns=list(turns))


def cases():
    """Fresh inputs and oracle states. No simulated readings."""
    t = _turn
    dates = ("check_in", "check_out")
    stay = dict(check_in="2027-06-03", check_out="2027-06-06")
    family = dict(adults=2, category="Family")
    return [
        _case("hotel", "a", "ky",
              t("Саламатсызбы, Twin категориясындагы бир бөлмө керек эле.",
                dict(category="Twin", rooms=1), *dates, "adults", "children_ages"),
              t("Балдар барбайт.",
                dict(category="Twin", rooms=1, children_ages="none"), *dates, "adults"),
              t("Эки чоң киши барабыз.",
                dict(category="Twin", rooms=1, children_ages="none", adults=2), *dates)),
        _case("sport", "a", "ky",
              t("Салам, йогага келсек дейбиз.",
                dict(service="yoga"), "kind", "participants"),
              t("Курбум экөөбүз.",
                dict(service="yoga", participants=2), "kind"),
              t("Азырынча бир жолку сабакка эле.",
                dict(service="yoga", participants=2, kind="class"), "session_id")),
        _case("hotel", "b", "mixed",
              t("Hi, хотим заехать 2027-06-03, выехать 2027-06-06.",
                stay, "adults", "children_ages", "rooms"),
              t("Балдарсыз. Three adults.",
                dict(stay, children_ages="none", adults=3), "rooms"),
              t("Кстати, категория Family, please.",
                dict(stay, children_ages="none", adults=3, category="Family"), "rooms")),
        _case("sport", "b", "mixed",
              t("Привет, интересует разовое занятие.",
                dict(kind="class"), "service", "participants", "session_id"),
              t("By the way, төрт киши болобуз.",
                dict(kind="class", participants=4), "service", "session_id"),
              t("А, про направление забыл. Swimming, пожалуйста.",
                dict(kind="class", participants=4, service="swimming"), "session_id")),
        _case("hotel", "c", "en",
              t("Hi, two adults here.",
                dict(adults=2), *dates, "children_ages", "rooms"),
              t("Not sure of the child's age yet. We'd like Family.",
                family, *dates, "children_ages", "rooms"),
              t("Just checked. The child is 7 years old.",
                dict(family, children_ages="7"), *dates, "rooms")),
        _case("sport", "c", "en",
              t("Hey, there'll be three of us.",
                dict(participants=3), "service", "kind"),
              t("Don't change the headcount. We're going with swimming.",
                dict(participants=3, service="swimming"), "kind"),
              t("Just a single class for now, thanks.",
                dict(participants=3, service="swimming", kind="class"), "session_id")),
        _case("hotel", "d", "ru",
              t("Добрый вечер, по категории выбрали Double.",
                dict(category="Double"), *dates, "adults", "children_ages", "rooms"),
              t("Категорию не меняйте. И ещё, детей с нами не будет.",
                dict(category="Double", children_ages="none"), *dates, "adults", "rooms"),
              t("По номерам определились, берём два номера.",
                dict(category="Double", children_ages="none", rooms=2), *dates, "adults")),
        _case("sport", "d", "ru",
              t("Добрый день, хотим на плавание.",
                dict(service="swimming"), "kind", "participants"),
              t("Кстати, нас будет шестеро.",
                dict(service="swimming", participants=6), "kind"),
              t("Передумали, меняем направление на йогу. Занятие разовое.",
                dict(service="yoga", participants=6, kind="class"), "session_id")),
    ]


def scripted():
    """Ideal literal readings to exercise the offline server, never sent to providers."""
    def read(*changes, intent="update"):
        return dict(intent=intent, ask="", changes=[
            dict(field=field, value=value, evidence=span) for field, value, span in changes])

    scripts = {
        "hotel_25_a": (
            read(("category", "Twin", "Twin"), ("rooms", "1", "бир бөлмө")),
            read(("children_ages", "none", "Балдар барбайт"), intent="supplement"),
            read(("adults", "2", "Эки чоң киши барабыз"))),
        "sport_25_a": (
            read(("service", "yoga", "йогага")),
            read(("participants", "2", "Курбум экөөбүз"), intent="supplement"),
            read(("kind", "class", "бир жолку сабакка"))),
        "hotel_25_b": (
            read(("check_in", "2027-06-03", "2027-06-03"), ("check_out", "2027-06-06", "2027-06-06")),
            read(("children_ages", "none", "Балдарсыз"), ("adults", "3", "Three adults")),
            read(("category", "Family", "Family"), intent="supplement")),
        "sport_25_b": (
            read(("kind", "class", "разовое занятие")),
            read(("participants", "4", "төрт киши болобуз"), intent="supplement"),
            read(("service", "swimming", "Swimming"))),
        "hotel_25_c": (
            read(("adults", "2", "two adults here")),
            read(("category", "Family", "Family")),
            read(("children_ages", "7", "7"))),
        "sport_25_c": (
            read(("participants", "3", "there'll be three of us")),
            read(("service", "swimming", "swimming")),
            read(("kind", "class", "single class"))),
        "hotel_25_d": (
            read(("category", "Double", "Double")),
            read(("children_ages", "none", "детей с нами не будет")),
            read(("rooms", "2", "берём два номера"))),
        "sport_25_d": (
            read(("service", "swimming", "плавание")),
            read(("participants", "6", "нас будет шестеро"), intent="supplement"),
            read(("service", "yoga", "йогу"), ("kind", "class", "Занятие разовое"))),
    }
    plan = cases()
    for case in plan:
        for turn, script in zip(case["turns"], scripts[case["id"]], strict=True):
            turn["script"] = script
    return plan
