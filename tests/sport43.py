"""Synthetic yoga follow-ups. Amounts use the per-participant rates in axon.supply."""
from questions41 import ask
from questions42 import info


def cases():
    result = []

    def add(name, *turns, two=False):
        result.append(dict(id="sport_43_" + name, profile="sport", two=two, turns=list(turns)))

    # With one request, stage41 starts with three memberships. With two,
    # request 1 is a class for two and request 2 is the same membership order.
    add("price_then_edit",
        ask("Подруга тоже хочет с нами. Во сколько обойдутся абонементы, если добавить ещё одну?",
            "estimate", "1", "ru", "12 000 KGS", "3 000 KGS больше", "участников — 4",
            edit=("participants", "+1N")),
        ask("She’s in! Please add one more person to my request.",
            "change", "1", "en", "Participants — 4", "?",
            edit=("participants", "+1N"), expected={"participants": 4}),
        ask("Жок, ал бара албайт экен. Эч нерсени өзгөртпөңүз.", "keep", "", "ky", "Макул"))

    add("price_ky",
        ask("Бизге дагы бир киши кошулса, баарыбызга канча сом болот? Азырынча эсептеп эле бериңизчи.",
            "estimate", "1", "ky", "12 000 KGS", "3 000 KGS кымбат", "саны — 4",
            edit=("participants", "+1N")),
        info("And what was the total before that?", "total:1", "en", "9,000 KGS"))

    pending = "Can you add another person to one of my yoga requests, please?"
    add("two_pauses",
        ask(pending, "clarify", "", "en", "Which request"),
        ask("Hang on, what was the total for the drop-in class?", "aside", "total:1", "en",
            "1,000 KGS", "#1", previous=pending),
        ask("А в абонементе сколько занятий на человека?", "aside", "terms:2", "ru",
            "8 занятий", "№2", target=2, previous=pending),
        ask("Абонементке кошуңузчу.", "change", "2", "ky", "саны — 4", "?",
            edit=("participants", "+1N"), expected={"participants": 4}, target=2, previous=pending),
        two=True)

    pending = "Надо ещё одного человека вписать в одну из моих заявок на йогу."
    add("withdraw",
        ask(pending, "clarify", "", "ru", "какой заявке"),
        info("Хотела в разовую, но уже не надо. Сколько там было к оплате?",
             "total:1", "ru", "1 000 KGS", "№1", previous=pending),
        info("Абонементке канча сом төлөшүбүз керек эле?", "total:2", "ky", "9 000 KGS", "өтүнмө", target=2),
        two=True)

    add("drop_in",
        ask("Just pricing it out for now. If my brother joined us for the single class, what would we owe?",
            "estimate", "1", "en", "1,500 KGS", "500 KGS more", "Participants — 3",
            edit=("participants", "+1N")),
        info("А сейчас за разовое сколько в заявке?", "total:1", "ru", "1 000 KGS", "№1"),
        two=True)

    pending = "Йогага берген өтүнмөлөрүмдүн бирине дагы бир киши кошуп коюңузчу."
    add("replace_delta",
        ask(pending, "clarify", "", "ky", "Кайсы өтүнмө"),
        ask("В ту, где абонемент. Ой, в итоге нас будет пятеро, укажите пять человек.",
            "change", "2", "ru", "участников — 5", "?",
            edit=("participants", "5"), expected={"participants": 5}, previous=pending, target=2),
        two=True)
    return result
