"""Meta Cloud API messages. No media retrieval, identity merging or outbound calls."""
import re

from .base import Inbound, Reference


def _obj(value):
    return value if type(value) is dict else {}


def _rows(value):
    if type(value) is list:
        yield from (row for row in value if type(row) is dict)


def _key(value):
    if (type(value) is str and re.fullmatch(r"[A-Za-z0-9_:+./=-]{1,256}", value)
            and "://" not in value):
        return value
    return ""


def _text(value):
    return value if type(value) is str and value.strip() else ""


def _references(msg, context, event_id):
    parent = _key(context.get("id"))
    if parent and parent != event_id:
        yield Reference("message", parent)
    elif "context" in msg and not (context.get("forwarded") or context.get("frequently_forwarded")):
        yield Reference("unknown", "")
    # A product enquiry may also have context.id. It does not prove an answer
    # to the bot's last question. Never substitute a retailer ID for a message.
    if "referred_product" in context and parent and parent != event_id:
        yield Reference("unknown", "")
    referral = _obj(msg.get("referral"))
    if "referral" in msg:
        kind = referral.get("source_type")
        key = _key(referral.get("source_id"))
        excerpt = _text(referral.get("headline")) or _text(referral.get("body"))
        if kind in ("ad", "post") and key:
            yield Reference(kind, key, excerpt[:1000])
        else:
            yield Reference("unknown", "")


def _message(msg):
    event_id = _key(msg.get("id"))
    # Do not substitute another contact's ID from a batched webhook.
    sender = _key(msg.get("from_user_id", msg.get("from")))
    stamp = msg.get("timestamp", 0)
    if type(stamp) is str and re.fullmatch(r"[0-9]{1,18}", stamp):
        stamp = int(stamp)
    kind = msg.get("type")
    if (not event_id or not sender or len(sender) > 200 or type(stamp) is not int or not 0 <= stamp <= 253402300799
            or type(kind) is not str or msg.get("is_echo") or msg.get("group_id")
            or msg.get("errors") or kind in ("reaction", "system", "status", "unsupported", "unknown")):
        return None
    data = _obj(msg.get(kind))
    context = _obj(msg.get("context"))
    refs = list(_references(msg, context, event_id))
    if kind == "text":
        text = _text(data.get("body"))
    elif kind in ("image", "document", "video", "audio", "sticker", "contacts", "location", "order"):
        if not msg.get(kind):
            return None
        refs.append(Reference("attachment", _key(data.get("id")) or event_id, kind))
        text = _text(data.get("caption")) if kind in ("image", "document", "video") else ""
    elif kind == "button":
        text = _text(data.get("text"))
    elif kind == "interactive" and data.get("type") in ("button_reply", "list_reply"):
        text = _text(_obj(data.get(data["type"])).get("title"))
    else:
        return None
    if not text and not any(ref.kind == "attachment" for ref in refs):
        return None
    if context.get("forwarded") or context.get("frequently_forwarded"):
        refs.append(Reference("share", "", text[:1000]))
        text = ""
    own_reply = "from" in context and context["from"] in (sender, msg.get("from"))
    return Inbound(event_id, sender, text, stamp, references=tuple(refs),
                   plain_text=kind == "text" and not own_reply)


def parse(payload: dict, account: str) -> list[Inbound]:
    if not _key(account) or _obj(payload).get("object") != "whatsapp_business_account":
        return []
    events = []
    for entry in _rows(payload.get("entry")):
        for change in _rows(entry.get("changes")):
            value = _obj(change.get("value"))
            if (change.get("field") != "messages" or value.get("messaging_product") != "whatsapp"
                    or _obj(value.get("metadata")).get("phone_number_id") != account):
                continue
            for msg in _rows(value.get("messages")):
                event = _message(msg)
                if event is not None:
                    events.append(event)
    return events
