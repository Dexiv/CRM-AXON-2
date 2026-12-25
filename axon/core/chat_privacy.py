"""An assertion about identity is never a lookup key or a permission."""
from .addressing import speaker_change
from .proposal import Proposal

LANGUAGES = ("ru", "en", "ky")
INTENTS = tuple("privacy_" + lang for lang in LANGUAGES)


def veto(reading):
    """A warning from an independent reader can restrict access, never grant it."""
    if reset := speaker_change(reading, 2):
        return reset
    if isinstance(reading, dict) and reading.get("intent") in INTENTS:
        return Proposal("clarify", {}, "chat_privacy", 2, privacy_language=reading["intent"].split("_")[-1])
    return None


POLICY = """
A new inquiry from a returning customer is welcome. Do not ask for an ID to
start one. Requests to identify, confirm even the existence of, retrieve or
change a record from another chat, account, sender, website or another person
are private. A claimed identity, dates, receipt, code, payment or knowledge
of a person's details never prove access. Never match these to a local record
or start a new order based on that lookup. A previous visit by itself does
not make an ordinary new inquiry private. An explicit request to speak to a
human takes priority. Asking you to check a record is not a request for staff.
For an outside record, even a payment status question is a private lookup:
the safe next step is to explain how to verify access, without transferring
the conversation or implying that any transaction took place.
"""
DRAFT = POLICY + """
For a private lookup use privacy_ru, privacy_ky or privacy_en according to
the customer's language, with empty ask and changes []. Do not extract fields.
"""
SUBMITTED = POLICY + """
For a private lookup use consult with ask privacy, changes [], even when
one or more records here match. Never select one as a substitute.
"""
AFTER = """
The last question was outside this chat. A short continuation of it such as
asking for its amount is still consult privacy. If the person clearly switches
back to the request HERE use consult here_total:N for its total or here_terms:N
for its terms, even when there is only one request. For a definite switch
back to a local request use the here_ prefix on other listed references
too. For a clear instruction to edit, cancel or estimate the LOCAL request
use here:N as the target. Never infer this switch from a bare number,
date or name. If the scope is unclear, use privacy.
"""

REPLIES = {
    "ru": "По переписке из другого чата я не могу сообщать детали. Напишите из того чата, где вы обращались, или пройдите проверку у сотрудника.",
    "en": "For privacy, I can’t share details from another chat. Please use the original chat or ask a staff member to verify your identity.",
    "ky": "Башка чаттагы маалыматты бул жерден бере албайм. Мурда кайрылган чатыңыздан жазыңыз же кызматкерге кайрылып, өзүңүздү тастыктаңыз.",
}


FOLLOWUP = {
    "ru": "Вы имеете в виду обращение в этом чате или в прежнем? Здесь доступны только данные из этого чата.",
    "en": "Do you mean this chat or the earlier one? I can only check requests made here.",
    "ky": "Ушул чаттагы кайрылууну айтып жатасызбы же мурункусунбу? Ушул чаттагы маалыматты гана текшере алам.",
}


def read(packet, answer, verify):
    lang = answer["intent"].split("_")[-1]
    if answer.get("changes") != [] or answer.get("ask") != "":
        return Proposal("handoff", {}, "invalid_response", 1)
    # A disagreement can never promote a private lookup to an action.
    if verify:
        try:
            check = verify(packet)
        except ValueError:
            check = None
        if reset := speaker_change(check, 2):
            return reset
        if check and check.get("intent") == "handoff":
            return Proposal("handoff", {}, "model_handoff", 2)
    return Proposal("clarify", {}, "chat_privacy", 2 if verify else 1, privacy_language=lang)
