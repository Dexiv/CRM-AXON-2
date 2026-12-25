"""Synthetic hotel follow-ups after submission, AXON 0.43 (ТЗ 3.2.1, 3.2.3–3.2.5)."""
from questions41 import ask
from questions42 import answer, info


def cases():
    # Twin at 5,000 KGS per room-night. Submitted stays are March 5–7 and 10–13.
    move = "Ребят, продлите мне одну из поездок на ночь, плиз."
    quote = "What would one extra night cost us in total on one of our stays? Just checking."
    return [
        dict(id="hotel_43_correct_date", profile="hotel", two=True, turns=[
            ask(move, "clarify", "", "ru", "заявке", "?"),
            ask("Hang on, what was the total for #2?", "aside", "total:2", "en",
                "#2", "15,000 KGS", target=2, previous=move),
            ask("По первой. Ой, я напутала, выезд поставьте на 9 марта.", "change", "1", "ru",
                "№1", "Выезд", "2027-03-09", "?", previous=move,
                edit=("check_out", "2027-03-09"), expected={"check_out": "2027-03-09"}),
            info("А в поданной заявке №1 сколько? Коротко.", "total:1", "ru:brief",
                 "№1", "10 000 KGS", limit=42),
        ]),
        dict(id="hotel_43_estimate_selector", profile="hotel", two=True, turns=[
            ask(quote, "clarify", "", "en", "request", "?"),
            ask("Там, где заезд 5 марта.", "estimate", "1", "ru",
                "Предварительно", "15 000 KGS", "5 000 KGS", "2027-03-08",
                previous=quote, edit=("check_out", "+1D")),
            info("Just the original total for #1 please.", "total:1", "en:brief",
                 "#1", "10,000 KGS", limit=42),
        ]),
        dict(id="hotel_43_shorter", profile="hotel", draft={"check_out": "2027-03-06"}, turns=[
            info("Сколько выходит в черновике за одну ночь?", "draft:1", "ru",
                 "№2", "5 000 KGS"),
            info("Канчага арзандады? Айырмасын эле айтыңызчы.", "compare:1", "ky:brief",
                 "5 000 KGS", "арзан", limit=34),
            info("And how much was the original request?", "total:1", "en",
                 "#1", "10,000 KGS"),
        ]),
        dict(id="hotel_43_ky_decline", profile="hotel", turns=[
            info("Азырынча жокко чыгарбаңыз. Кайсы күнгө чейин акысыз жокко чыгарса болот?",
                 "cancel_terms:ky", "ky", "мөөнөт", "маалыматым жок", "кесиптеш", help=True),
            answer("Жок, кереги жок.", "keep", "ky", "Макул", limit=45),
        ]),
        dict(id="hotel_43_luggage", profile="hotel", turns=[
            info("Слушайте, а после выезда можно у вас чемодан до вечера оставить?",
                 "missing:ru:permission", "ru", "разрешено", "коллег", help=True),
            answer("Ага, давайте.", "accept_help", "ru", "очеред", "чат"),
        ]),
    ]
