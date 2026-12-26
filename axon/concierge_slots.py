"""Supplemental exact slots over trusted normalized text; no guessing dates or policy."""
import re

PRICE = r"\b(?:цена|цену|цены|стоим\w*|стоит|сколько\s+стоит|тариф\w*|price|prices|cost|rate|rates|баа\w*|канча\s+турат)\b"
NEAR = r"\b(?:соседни\w*\s+дат\w*|ближайш\w*\s+дат\w*|другие\s+дат\w*|nearby(?:\s+dates)?|flexible\s+dates|alternative\s+dates|башка\s+дат\w*|жакын\s+күн\w*)\b"
ADULTS_ONLY = r"\b(?:все\s+взрослые|только\s+взрослые|без\s+детей|all\s+adults|adults\s+only|no\s+children|балдар\s+жок|чоң\s+кишилер\s+гана)\b"
ADULT_COUNT = r"\b(?:\d{1,2}|один|два|двое|три|трое|четыре|четверо|one|two|three|four|five|six|seven|eight)\s+(?:взросл(?:ый|ых|ые)|adults?)\b"
NEGATED = r"\b(?:не|not|no)\s+(?:все\s+взрослые|all\s+adults|adults\s+only|ближайш\w*\s+дат\w*|nearby\s+dates)\b"
SAFE_MORE = ("ценой цене стоимость цена цену цены стоит сколько price prices cost rate rates баасы баа канча турат "
             "покажи покажите вариант варианты альтернатива альтернативы alternative alternatives есть еще "
             "да давайте ok yes ага all adults взрослые только без детей коноктор датасы "
             "на другое другие күндөргө шамасында боюнча мүмкүнбү келүү кетүү эртең бүгүн")


def extras(text, context):
    """Return understood intent phrases with flags or None for ambiguity.

    These flags never bind room stock. Prior options are not authorization: they
    carry only explicit preferences of the same validated multi-turn query.
    """
    ctx=context or {}
    price=bool(re.search(PRICE,text) or ctx.get("_price") is True)
    nearby=bool(re.search(NEAR,text) or ctx.get("_nearby") is True)
    adults=bool(re.search(ADULTS_ONLY,text) or re.search(ADULT_COUNT,text) or ctx.get("_adults") is True)
    if re.search(NEGATED,text):
        return text,price,False,False
    clean=re.sub(ADULTS_ONLY," ",text)
    clean=re.sub(NEAR," ",clean)
    clean=re.sub(PRICE," ",clean)
    return clean,price,adults,nearby


# Only explicit public tariff preferences. A question about the holiday package
# is not consent to buy it; a request for no package cannot be widened silently.
NO_PACKAGE = r"\b(?:без\s+(?:(?:новогодн\w*|праздничн\w*|этого|данного|обязательн\w*)\s+)?пакет\w*|обычн\w*\s+тариф\w*|только\s+проживание|without\s+(?:(?:the|a|new\s+year|holiday)\s+)*package|no\s+(?:holiday\s+)?package|regular\s+rate|room\s+only|(?:(?:жаңы\s+жылдык|майрамдык|бул)\s+)?пакетсиз|пакет\s+албай)\b"
ANY_RATE = r"\b(?:любой\s+тариф|любой\s+вариант\s+тарифа|пакет\s+тоже\s+подойдет|any\s+rate|package\s+is\s+fine|каалаган\s+тариф)\b"
PACKAGE_QUESTION = r"\b(?:обязател\w*\s+(?:ли\s+)?(?:(?:новогодн\w*|праздничн\w*)\s+)?пакет\w*|пакет\w*\s+обязател\w*|только\s+(?:(?:новогодн\w*|праздничн\w*)\s+)?пакет\w*|package\s+mandatory|mandatory\s+package|package\s+required|is\s+(?:the\s+)?package\s+required|пакет\s+милдетт\w*)\b"


def package_intent(text):
    """Return a specific preference or information-only intent, never infer consent."""
    no=bool(re.search(NO_PACKAGE,text));any_rate=bool(re.search(ANY_RATE,text))
    if no and re.search(r"\b(?:не\s+(?:хочу|нужен|нужна)\s+без\s+пакет\w*|not\s+without\s+(?:the\s+)?package|not\s+room\s+only)\b",text):
        return "ambiguous"
    if any_rate and re.search(r"\b(?:не\s+любой\s+тариф|not\s+any\s+rate|no\s+package|пакет\s+не\s+подойдет)\b",text):
        return "ambiguous"
    if no and any_rate:
        return "ambiguous"
    if no:
        return "standard"
    if any_rate:
        return "any"
    if re.search(PACKAGE_QUESTION,text):
        return "policy"
    return None


def package_text(text):
    # Drop only recognized preference phrases. Other constraints remain for the
    # strict slot validator (e.g. a request for a discount or included dinner).
    for pattern in (NO_PACKAGE,ANY_RATE,PACKAGE_QUESTION):
        text=re.sub(pattern," ",text)
    return text
