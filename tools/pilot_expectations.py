"""Independent visible results for the fixed synthetic bank, never sent to a provider."""
# Deliberately do not import the renderer, sales engine or profile templates.
# Offline responses to a validation retry. These change the span only, never
# the value, the first attempt, the customer's text or the expected outcome.
REPAIR_EVIDENCE = {
    ("sport_09_a", 2): "нас будет 4",
    ("sport_membership_replaces_slot", 3): "Нас двое",
    ("sport_18_number_withdrawal", 4): "всё-таки двое участников",
    ("sport_18_human_priority", 2): "всего два человека",
    ("florist_18_pause", 5): "всё же пять букетов",
}

STAGES = {
    "hotel_year_in_context": ("intake", "intake", "offered"),
    "hotel_pause_and_short_answer": ("intake", "intake", "offered", "offered"),
    "hotel_change_after_quote": ("intake", "offered", "offered"),
    "hotel_family_condition": ("intake", "intake"),
    "hotel_english_twin": ("intake", "offered"),
    "hotel_kyrgyz_staff": ("intake", "intake"),
    "hotel_group_total": ("intake", "intake", "intake"),
    "hotel_unauthorized_payment": ("intake", "intake"),
    "sport_single_session": ("intake", "offered"),
    "sport_membership_replaces_slot": ("intake", "intake", "offered"),
    "sport_switch_service": ("intake", "intake", "intake"),
    "apparel_color_choice": ("selection", "pickup_or_delivery", "review"),
    "apparel_correction": ("pickup_or_delivery", "pickup_or_delivery", "review"),
    "apparel_delivery_form": ("selection", "pickup_or_delivery", "delivery"),
    "florist_pickup_not_wedding": ("collection", "review"),
    "florist_delivery_condition": ("collection", "collection"),
}

QUESTIONS = {
    "item": "Что указать в поле «Вид одежды»?",
    "quantity": "Сколько штук вам нужно?",
    "palette": "Какую палитру предпочитаете — белую, яркую или пастельную?",
    "bouquets": "Сколько букетов подготовить?",
    "service": "Уточните, пожалуйста, «Услуга».",
    "kind": "Вас интересует разовое посещение или абонемент?",
    "check_in": "Когда планируете заехать?",
    "check_out": "Какая дата выезда с учётом года?",
    "adults": "Сколько взрослых приедет?",
    "children_ages": "Если с вами будут дети, сколько лет каждому?",
    "rooms": "Уточните, пожалуйста, «Номера».",
    "session_id": "Уточните, пожалуйста, «Код занятия».",
    "participants": "Сколько человек планирует прийти?",
    "size": "Какой размер вам подойдёт?",
    "color": "Какой цвет вы предпочитаете?",
    "fulfillment": "Вам удобнее самовывоз или доставка?",
    "pickup_date": "На какую дату запланировать самовывоз (день, месяц и год)?",
    "add_card": "Добавить открытку?",
}

OFFERS = {
    "hotel": ("rate-a", "Демо · Twin", "За номер за ночь, два взрослых"),
    "sport_single_session": ("yoga-class", "Демо · Йога", "Одно занятие на участника"),
    "sport_membership_replaces_slot": ("yoga-membership", "Демо · Абонемент на йогу",
                                        "8 занятий на участника"),
}


def bind(cases, *, holdout=False, continuity=False):
    """Fail before calls if a step has no independent expectation."""
    if holdout and continuity:
        raise ValueError("incompatible pilot banks")
    for case in cases:
        turns = case["turns"]
        # This bank's first message supplies a month and two days, without a year.
        if case.get("id") == "hotel_year_in_context":
            turns[0]["year_only"] = True
        if continuity:
            stages = [step.get("stage") for step in turns]
            if (case.get("profile") not in ("hotel", "sport")
                    or any(step.get("stage") != ("offered" if step.get("quote_kgs") else "intake")
                           or (step.get("quote_kgs") and step["ask"]) for step in turns)):
                raise ValueError("inconsistent continuity expectations")
        elif holdout:
            stages = [step.get("stage") for step in turns]
            if (not all(type(stage) is str and stage.strip() for stage in stages)
                    or any(step.get("quote_kgs") is not None for step in turns)):
                raise ValueError("inconsistent holdout expectations")
        else:
            stages = STAGES[case["id"]]
        # The base and holdout banks predate the optional 0.9 profile field. The stricter
        # expectation is local to grading and is never included in a model call.
        totals = {"hotel_group_total": (3, "трое"), "hotel_09_d": (5, "всего 5 человек")}
        if case.get("id") in totals:
            count, excerpt = totals[case["id"]]
            for step in turns:
                step["facts"]["guest_count"] = count
            changes = turns[0]["script"]["changes"]
            total = {"field": "guest_count", "value": str(count), "evidence": excerpt}
            if total not in changes:
                changes.append(total)
        for step, stage in zip(turns, stages, strict=True):
            if step.get("stage", stage) != stage or not set(step["ask"]) <= QUESTIONS.keys():
                raise ValueError("inconsistent pilot expectations")
            step["stage"] = stage
            if step.get("quote_kgs"):
                key = case["profile"]
                if key == "sport":
                    key = "sport_membership_replaces_slot" if continuity else case["id"]
                step["offer_check"] = OFFERS[key]
            elif (not step["ask"] and stage not in ("delivery", "review")
                  and step["script"]["intent"] not in ("pause", "acknowledge", "handoff")):
                raise ValueError("missing pilot reply expectation")


def reaction(step):
    # Only the legacy banks use the simulated intent for pause and acknowledgement.
    return step["reaction"] if "reaction" in step else step["script"]["intent"]


def expected_reply(step, asked):
    if step.get("year_only") and asked == "check_in" and asked in step["ask"]:
        return "Какой год вы имеете в виду?"
    if step["mode"] == "waiting":
        return None
    if step.get("reaction") == "period_year" and asked in step["ask"]:
        return "Уточните, пожалуйста, год для новых дат."
    if step["ask"]:
        return QUESTIONS[asked] if asked in step["ask"] else None
    intent = reaction(step)
    if intent == "pause":
        return "Хорошо, напишите, когда будете готовы."
    if intent == "acknowledge":
        return "Пожалуйста!"
    if intent == "deferred_detail":
        return "Спасибо, учту. К остальным деталям можно вернуться позже."
    if intent == "handoff":
        return None
    if step.get("quote_kgs"):
        rate, label, terms = step["offer_check"]
        # Independent fixture prices. Validate both the unit and the total.
        prices = {"rate-a":5000, "yoga-class":500, "yoga-membership":3000}
        def money(n):
            return format(n,",").replace(",", " ") + " KGS"
        facts = step["facts"]
        if "check_in" in facts:
            from datetime import date
            start = date.fromisoformat(facts["check_in"])
            end = date.fromisoformat(facts["check_out"])
            count = (end - start).days
            scope = (f"Заезд {start:%d.%m.%Y}, выезд {end:%d.%m.%Y}. "
                     f"Номеров — {facts['rooms']}, взрослых — {facts['adults']}, без детей.")
        else:
            count = facts["participants"]
            scope = f"Участников — {count}."
            if "session_id" in facts:
                scope += f" Код занятия — {facts['session_id']}."
        unit = prices[rate]
        price = " — " + money(unit) if count>1 else ""
        return (f"{label}. {scope} {terms}{price}. Итого {money(unit*count)}. "
                "Если всё подходит, подтвердите отправку заявки.")
    if step["stage"] == "delivery":
        return "Заполните поле «Адрес доставки» в форме."
    return "Проверьте заполненные данные. После вашего подтверждения отправлю заявку."


def visible_errors(step, asked, result, messages):
    """Check both the HTTP result and all persisted output from this turn."""
    reply = expected_reply(step, asked)
    outputs = [(m["author"], m["body"]) for m in messages if m["author"] != "client"]
    expected = ([("system", "Запрос в очереди. Ожидаем сотрудника.")] if step["mode"] == "waiting"
                else [("assistant", reply)])
    issues = []
    if result.get("reply") != reply or outputs != expected:
        issues.append("visible_reply")
    if step.get("quote_kgs"):
        offer = result.get("offer") or {}
        if (tuple(offer.get(k) for k in ("rate_id", "label", "terms")) != step["offer_check"]
                or offer.get("simulation") is not True or offer.get("currency") != "KGS"):
            issues.append("offer_terms")
    return issues

