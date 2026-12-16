"""Conservative conversational wrappers for the complete fragment parser.

Only the edges of the message may contain extra greetings and inquiries.
Never drop an unrecognized clause to salvage an otherwise valid price request.
"""
import re

from . import fragments
from .assistant import _AMBIGUOUS, _public, staff_reason
from .language import _options, extract, per_unit


_POLITE = (
    "здравствуйте", "привет", "добрый день", "добрый вечер", "доброе утро", "доброго дня",
    "подскажите", "скажите", "пожалуйста", "подскажите пожалуйста", "пжл", "пжлст",
    "будьте добры", "можно узнать", "хотелось бы узнать", "спасибо", "заранее спасибо",
    "hello", "hi", "please", "thank you", "thanks",
)
_PRICE = (
    "сколько стоит", "сколько стоят", "сколько будет стоить", "сколько это стоит", "сколько это будет стоить",
    "сколько выйдет", "сколько получится", "сколько обойдётся", "сколько обойдется",
    "во сколько обойдётся", "во сколько обойдется", "сколько всего", "сколько по цене",
    "какая цена", "какая стоимость", "какова стоимость", "стоимость", "цена", "цену",
    "стоимость и наличие", "наличие и стоимость", "цена и наличие", "наличие и цена",
    "места и цена", "how much", "how much is", "what is the price", "what is the total",
)
_AVAILABILITY = (
    "есть ли", "есть ли у вас", "у вас есть", "есть места", "есть ли места", "есть ли в наличии", "по наличию",
    "в наличии", "наличие", "is there availability", "any availability",
)
_MONTHS = {
    "янв": "января", "фев": "февраля", "февр": "февраля", "мар": "марта", "апр": "апреля",
    "июн": "июня", "июл": "июля", "авг": "августа", "сен": "сентября", "сент": "сентября",
    "окт": "октября", "ноя": "ноября", "нояб": "ноября", "дек": "декабря",
}
_SHORT_MONTH = re.compile(r"(?<=[0-9])\s+(" + _options(_MONTHS) + r")(?!\w)\.?", re.I)


def inquiry_body(text, lexicon):
    nouns = _options(lexicon.get("availability_nouns", ()))
    available = rf"(?:есть(?:\s+ли)?(?:\s+у\s+вас)?|у\s+вас\s+есть)\s+свободн(?:ый|ая|ое|ые)\s+{nouns}"
    ask = _options((*_PRICE, *_AVAILABILITY, *lexicon.get("inquiry_starts", ())))
    polite = _options(_POLITE)
    left = re.compile(rf"(?:(?P<ask>{available}|{ask})|{polite})(?!\w)(?:[\s!:]|[.,](?!\d))*", re.I)
    right = re.compile(
        rf"(?<!\w)(?:(?:(?:и|а)\s+)?(?P<ask>{available}|{ask}|есть\s+{nouns}|есть|сколько|свободн(?:о|ы|а|ен)|"
        rf"доступн(?:о|ы|а|ен)|available)|{polite})[\s.,!?]*\Z", re.I)
    start, stop = len(text) - len(text.lstrip()), len(text.rstrip())
    inquiry = False
    # Bounded to keep repeated salutation chains cheap. All residue is parsed
    # by the strict grammar, including disagreement and any extra requests.
    for _ in range(8):
        mark = left.match(text, start, stop)
        if not mark:
            break
        inquiry |= bool(mark["ask"])
        start = mark.end()
    leading_inquiry = inquiry
    for _ in range(8):
        mark = right.search(text, start, stop)
        if not mark:
            break
        inquiry |= bool(mark["ask"])
        stop = mark.start()
    if "?" in text and not inquiry:
        return None
    body = text[start:stop].rstrip()
    # A separate trailing price question does not turn a tentative answer
    # such as "Взрослые: 2?" into confirmed evidence.
    if leading_inquiry:
        body = body.rstrip("?! ")
    if not body or _AMBIGUOUS.search(body):
        return None
    return start, body


def _expand(body, start, lexicon):
    """Carry the exact original character interval through each normalization."""
    units = _options([unit for terms in lexicon["fields"].values() for unit in terms.get("units", ())])
    compact = re.compile(rf"(?<=[0-9])(?={units}(?!\w))", re.I)
    # A compact quantity adds one space, a month expands to a trusted literal.
    # Both edits are disjoint and performed in original string coordinates.
    edits = [(m.start(), m.end(), " ") for m in compact.finditer(body)]
    edits.extend((m.start(1), m.end(), _MONTHS[m[1].casefold()]) for m in _SHORT_MONTH.finditer(body))
    chunks, offsets = [], []
    cursor = 0
    for a, b, replacement in sorted(edits):
        chunks.append(body[cursor:a])
        offsets.extend((start+i, start+i+1) for i in range(cursor, a))
        chunks.append(replacement)
        offsets.extend([(start+a, start+b)] * len(replacement))
        cursor = b
    chunks.append(body[cursor:])
    offsets.extend((start+i, start+i+1) for i in range(cursor, len(body)))
    # Abbreviation punctuation must not hide the denominator in "2 взр. на ...".
    expanded = re.sub(rf"(?<!\w)({units})\.(?=\s|,|$)", r"\1 ", "".join(chunks), flags=re.I)
    return expanded, offsets


def parse(text, fields, lexicon):
    """Return the fragments contract with evidence spans in original code points."""
    if (not isinstance(text, str) or not 0 < len(text) <= 8000 or not lexicon
            or not lexicon.get("fields") or staff_reason(text) or per_unit(text, lexicon)):
        return None
    parts = inquiry_body(text, lexicon)
    if not parts:
        return None
    start, body = parts
    expanded, offsets = _expand(body, start, lexicon)
    if per_unit(expanded, lexicon):
        return None
    result = fragments.parse(expanded, fields, lexicon)
    if not result and lexicon.get("partial_dates") and not lexicon.get("range"):
        # Only a fresh conversation may retain the approved subset. A date
        # without a year or a clock time never supplies a product or a slot.
        public = [f for f in fields if _public({"title": "", **f}, set())]
        changes = extract(expanded, public, lexicon, None)
        allowed = set(lexicon.get("partial_fields", ()))
        if changes and all(c["field"] in allowed for c in changes):
            result = {"patch": {c["field"]: c["value"] for c in changes},
                      "spans": {c["field"]: c["span"] for c in changes}, "dates": None}
    if not result:
        return None
    result["spans"] = {key: [offsets[a][0], offsets[b-1][1]]
                       for key, (a, b) in result["spans"].items()}
    return result
