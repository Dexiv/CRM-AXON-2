"""Public descriptions of local CRM state. No supplier outcome is inferred here."""

_TEXT = {
    "current": (
        "Заявка передана в отдел продаж. Подтверждение услуги нужно проверить отдельно.",
        "The sales team has your request. Service confirmation is separate.",
        "Өтүнмө сатуу бөлүмүнө жөнөтүлдү. Кызматтын ырасталышын өзүнчө текшерүү керек."),
    "cancelled": (
        "Отдел продаж отменил эту заявку. Будет ли списание или возврат, пока подтвердить не могу.",
        "Sales cancelled this request. I can’t confirm any charge or refund yet.",
        "Сатуу бөлүмү бул өтүнмөнү жокко чыгарды. Акча алынарын же кайтарыларын азырынча ырастай албайм."),
    "replaced": (
        "Эту заявку заменили новой. Старый расчёт больше не действует.",
        "That version was replaced by an updated request.",
        "Бул вариант жаңыртылган өтүнмө менен алмаштырылган."),
    "withdrawn": (
        "Запрос на это изменение отозван.",
        "This change request was withdrawn.",
        "Бул өзгөртүү өтүнүчү кайтарып алынды."),
    "rejected": (
        "Отдел продаж отклонил это изменение.",
        "Sales declined this change.",
        "Сатуу бөлүмү бул өзгөртүүнү кабыл алган жок."),
    "closed": (
        "Отдел продаж закрыл эту заявку. Статус самой услуги нужно проверить отдельно.",
        "Sales closed this request. The service status needs a separate check.",
        "Сатуу бөлүмү бул өтүнмөнү жапты. Кызматтын абалын өзүнчө текшерүү керек."),
    "reconciling": (
        "Результат операции пока не подтверждён. Сначала нужно сверить его с поставщиком.",
        "The outcome is still unclear. It needs to be checked with the provider first.",
        "Операциянын жыйынтыгы тактала элек. Алгач кызмат көрсөтүүчүдөн тактоо керек."),
    "cancel_pending": (
        "Запрос на отмену на рассмотрении. Пока эту заявку нельзя изменить.",
        "Cancellation is under review. This request can’t be changed yet.",
        "Жокко чыгаруу өтүнүчү каралууда. Азырынча бул өтүнмөнү өзгөртүү мүмкүн эмес."),
    "change_pending": (
        "Изменения на рассмотрении. Пока действует исходная заявка.",
        "The changes are under review. The original request still applies.",
        "Өзгөртүүлөр каралууда. Азырынча баштапкы өтүнмө күчүндө."),
}
_TEXT["replacement_pending"] = _TEXT["change_pending"]


def describe(state, language):
    return _TEXT[state][("ru", "en", "ky").index(language)]


def withdraw(state, language, number):
    suffix = f" №{number}" if number else ""
    if state == "cancel_pending":
        return {"ru": f"Отозвать запрос на отмену и сохранить заявку{suffix}?",
                "en": f"Withdraw the cancellation and keep your request{suffix}?",
                "ky": f"Жокко чыгаруу өтүнүчүн кайтарып, өтүнмөнү{suffix} сактайлыбы?"}[language]
    return {"ru": f"Отозвать изменения и оставить исходную заявку{suffix}?",
            "en": f"Withdraw the changes and keep the original request{suffix}?",
            "ky": f"Өзгөртүүлөрдү кайтарып, баштапкы өтүнмөнү{suffix} калтыралыбы?"}[language]
