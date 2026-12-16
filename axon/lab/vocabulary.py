"""Laboratory sales vocabulary. No values for price, eligibility, inventory or consent."""


def language(profile):
    """Build an independent JSON-compatible dictionary for this profile."""
    fillers = ("здравствуйте привет пожалуйста спасибо я мы нам мне хочу хотим "
               "нужен нужна нужно нужны теперь будет на для и "
               "hi hello please i we want need a an for and").split()
    fillers += ["добрый день", "добрый вечер", "доброе утро", "хотелось бы", "would like"]
    if profile.get("adapter") == "exely":
        return {
            "range": ["check_in", "check_out"],
            "availability_nouns": ["номер", "номера", "комнаты"],
            "inquiry_starts": ["можно ли забронировать", "можно забронировать", "есть ли у вас"],
            "selection": "category",
            "denominators": ["номере", "комнату", "комнате", "человека", "гостя"],
            "quantity_group": ["adults", "rooms", "children_ages"],
            "fillers": fillers + ["забронировать", "бронь", "номер", "проживание", "нас",
                                  "едут", "едем", "приедем", "приедут", "book", "room"],
            "fields": {
                "check_in": {"prefixes": ["с", "заезд", "заезд с", "заезжаем", "from", "check-in"]},
                "check_out": {"prefixes": ["по", "до", "выезд", "выезжаем", "to", "until", "check-out"]},
                "adults": {"count_form": "person",
                           "units": ["взр", "взросл", "взрослый", "взрослая", "взрослых", "взрослые", "взрослого",
                                     "adult", "adults"],
                           "prefixes": ["взрослых", "взрослые", "adults"]},
                "rooms": {"count_form": "masculine", "units": ["номер", "номера", "номеров", "ном", "room", "rooms"],
                          "prefixes": ["номеров", "номера", "rooms"]},
                "children_ages": {"aliases": {"без детей": "none", "детей нет": "none",
                                              "нет детей": "none", "no children": "none"}},
                "category": {"aliases": {"twin": "Twin", "твин": "Twin", "double": "Double",
                                         "дабл": "Double", "family": "Family", "фэмили": "Family"}},
            },
        }
    if profile.get("adapter") == "sport":
        return {
            "fillers": fillers + ["записаться", "запишите", "меня", "по", "book", "to",
                                  "пока только расчёт", "пока только расчет"],
            # A calendar mention cannot establish a sellable product, date or slot.
            "partial_dates": True,
            "availability_nouns": ["место", "места"],
            "inquiry_starts": ["можно записаться", "можно ли записаться", "можно ли прийти", "можно прийти"],
            "headcount": "participants",
            "partial_fields": ["service", "participants"],
            "quantity_group": ["participants"],
            "fields": {
                "session_id": {"catalog_code": True},
                "service": {"aliases": {"йога": "yoga", "йогу": "yoga", "йоге": "yoga", "йоги": "yoga",
                                        "йогой": "yoga", "yoga": "yoga", "плавание": "swimming",
                                        "плавания": "swimming", "плаванию": "swimming", "swimming": "swimming"}},
                "kind": {"aliases": {"занятие": "class", "тренировка": "class", "тренировку": "class",
                                     "class": "class", "абонемент": "membership", "membership": "membership"}},
                "participants": {"count_form": "person", "aliases": {"на одного": 1, "на двоих": 2, "на троих": 3,
                                             "на четверых": 4, "вдвоём": 2, "вдвоем": 2,
                                             "втроём": 3, "втроем": 3},
                                 "units": ["участн", "чел", "участник", "участника", "участников", "человек", "человека",
                                           "participant", "participants", "people"],
                                 "prefixes": ["участников", "нас", "participants"]},
            },
        }
    return {}
