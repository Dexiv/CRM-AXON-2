"""A name is a revocable preference in one chat. Never use it for lookup or consent."""
import re
from .proposal import Proposal

LANGS=("ru","en","ky")
INTENTS=tuple(action+"_"+lang for action in ("name","greet","forget","switch") for lang in LANGS)
_WORD=re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")
GUIDANCE="""
Use the speaker's language suffix ru, ky or en. All these intents require
changes [] and empty ask except name. Explicitly different speaker, denying
being the previous person, changed owner or shared device now used by someone
else: switch, even if introducing themselves or asking for earlier details.
Not switch for a spelling correction, ordinary introduction or asking for
someone else. Forbid use of a name: forget. Other private lookup takes
priority over introduction. For a first-person introduction or correction use
name, ask word:N selecting the given name by letter-word index starting at 1.
Never take a negated or third person's name. When addressing=awaiting, a name
alone answers how to address the speaker. Do not infer language from a name.
Standalone greeting (including returning visitor): greet. Always handle a
substantive request over a greeting. Never require a name before helping.
"""


def words(text):
    return {"word:"+str(i):m[0] for i,m in enumerate(_WORD.finditer(text),1)
            if i<=32 and 1<len(m[0])<=40}


def state(chat):
    return "awaiting" if chat.preferred_name=="" else "normal"


def extend(schema,packet):
    props=schema["properties"]
    props["intent"]["enum"]=[*props["intent"]["enum"],*INTENTS]
    props["ask"]["enum"]=list(dict.fromkeys([*props["ask"]["enum"],*words(packet["text"])]))
    return GUIDANCE


def valid(intent,ask,changes,text):
    if intent not in INTENTS or changes!=[] or type(ask) is not str:
        return False
    return ask in words(text) if intent.startswith("name_") else ask==""


def speaker_change(reading, attempt):
    """A verified schema can restrict the current guest, never grant access."""
    if (isinstance(reading, dict) and reading.get("intent") in INTENTS
            and reading["intent"].startswith("switch_")
            and reading == dict(intent=reading["intent"], ask="", changes=[])):
        return Proposal("clarify", {}, "addressing", attempt, salutation=(reading["intent"], ""))


def proposal(packet,answer,verify):
    intent=answer["intent"]
    if not verify or not valid(intent,answer.get("ask"),answer.get("changes"),packet["text"]):
        return Proposal("handoff",{},"invalid_response",1)
    try:
        other=verify(packet)
    except ValueError:
        other={}
    if reset := speaker_change(other, 2):
        return reset
    if other!=answer:
        # Two matching references to the same literal name are sufficient
        # when only the presentation language differs. No inference of identity.
        if (packet.get("addressing")=="awaiting" and intent.startswith("name_")
                and other.get("intent") in INTENTS and other["intent"].startswith("name_")
                and other==dict(answer,intent=other["intent"])):
            return Proposal("clarify",{},"addressing",2,salutation=(intent,answer["ask"]))
        if "forget" in (intent.partition("_")[0],other.get("intent","").partition("_")[0]):
            intent="forget_"+intent.rsplit("_",1)[1]
        else:
            return Proposal("clarify",{},"address_uncertain",2,salutation=("unclear",""))
    return Proposal("clarify",{},"addressing",2,salutation=(intent,answer["ask"]))


RESTART = {
    "ru": "Понял, извините. Откройте, пожалуйста, новый чат, чтобы ваша переписка оставалась отдельной.",
    "en": "Sorry for the mix-up. Please start a new chat so your conversation stays separate.",
    "ky": "Кечиресиз, жаңылыпмын. Кат алышуулар аралашпашы үчүн жаңы чат баштаңыз.",
}


def respond(chat,text,intent,ask, *, event=None):
    # Called with the conversation locked, never during model inference.
    if intent=="unclear":
        chat.preferred_name = ""
        chat.save(update_fields=["preferred_name"])
        return "Подскажите, пожалуйста, как к вам обращаться?"
    role,lang=intent.split("_")
    if role == "switch":
        from .common import digest
        if not event:
            raise ValueError("missing switch event")
        chat.preferred_name = None
        chat.reply_language = lang
        chat.guest_reset_digest = digest([str(event), text])
        chat.save(update_fields=["preferred_name", "reply_language", "guest_reset_digest"])
        return RESTART[lang]
    if role=="greet":
        name=chat.preferred_name
        return {"ru":"Здравствуйте"+(f", {name}" if name else "")+"! Чем могу помочь?",
                "en":"Hello"+(f", {name}" if name else "")+"! How can I help?",
                "ky":"Саламатсызбы"+(f", {name}" if name else "")+"! Кантип жардам берейин?"}[lang]
    name=words(text).get(ask) if role=="name" else ""
    if name is None:
        raise ValueError("invalid name reference")
    # Opting out is complete. Do not leave a pending name question that
    # might reinterpret the next short message as a self-introduction.
    chat.preferred_name = name or None
    chat.save(update_fields=["preferred_name"])
    if not name:
        return {"ru": "Конечно, буду обращаться к вам без имени.",
                "en": "Of course, I’ll leave your name out.",
                "ky": "Макул, мындан ары атыңызды атабайм."}[lang]
    return {"ru":f"Приятно познакомиться, {name}!",
            "en":f"Nice to meet you, {name}!",
            "ky":f"Таанышканыма кубанычтамын, {name}!"}[lang]
