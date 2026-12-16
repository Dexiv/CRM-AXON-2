"""Ordinary bot private messages. The endpoint authenticates and identifies the bot."""
from .base import Inbound, Reference


def _obj(value):
    return value if type(value) is dict else {}


def _id(value):
    return str(value) if type(value) is int and 0 < value < 2**63 else ""


def _text(message):
    value = message.get("text") or message.get("caption")
    return value if type(value) is str and value.strip() else ""


def _source(source, field="message_id"):
    chat = _obj(source.get("chat")).get("id")
    key = _id(source.get(field))
    if type(chat) is int and 0 < abs(chat) < 2**63 and key:
        return f"{chat}:{key}"
    return ""


def _local_parent(msg, reply, account):
    # A Message nested in a reply can describe a different identity namespace.
    # Validate explicit metadata without inferring identity from quoted text.
    if any(k in reply for k in ("business_connection_id", "guest_query_id", "ephemeral_message_id",
                                "sender_chat", "message_thread_id", "is_topic_message")):
        return ""
    if "chat" in reply:
        chat = _obj(reply["chat"])
        if chat.get("type", "private") != "private" or _id(chat.get("id")) != _id(msg["chat"]["id"]):
            return ""
    if "from" in reply:
        author = _obj(reply["from"])
        sender = _id(author.get("id"))
        if sender not in (account, _id(msg["chat"]["id"])):
            return ""
        if "is_bot" in author and (type(author["is_bot"]) is not bool or author["is_bot"] != (sender == account)):
            return ""
    return _id(reply.get("message_id"))


def _references(msg, event_id, account):
    quote = _text(_obj(msg.get("quote")))
    reply = _obj(msg.get("reply_to_message"))
    external = _obj(msg.get("external_reply"))
    # The transport cannot address a private forum topic yet. Avoid silently
    # applying a topic answer to an unrelated question in the default chat.
    if any(k in msg for k in ("message_thread_id", "is_topic_message", "reply_to_checklist_task_id",
                              "reply_to_poll_option_id")) or ("reply_to_message" in msg and "external_reply" in msg):
        yield Reference("unknown", "")
    elif "reply_to_message" in msg:
        key = _local_parent(msg, reply, account)
        if key and key != event_id:
            yield Reference("message", key, (quote or _text(reply))[:1000])
        else:
            yield Reference("unknown", "")
    elif "external_reply" in msg:
        # Never fall back to a forwarded post if the external target itself
        # was supplied but is incomplete. The two IDs can denote different posts.
        source = external if "chat" in external or "message_id" in external else _obj(external.get("origin"))
        key = _source(source)
        yield Reference("share" if key else "unknown", key, quote[:1000])
    elif "quote" in msg:
        yield Reference("unknown", "", quote[:1000])
    for field in ("reply_to_story", "story"):
        if field in msg:
            key = _source(_obj(msg[field]), field="id")
            yield Reference("story" if key else "unknown", key)
    for kind in ("photo", "video", "voice", "audio", "animation", "document", "sticker",
                 "video_note", "contact", "location", "venue", "poll", "dice", "paid_media"):
        if kind in msg:
            # Use the incoming ID, not a download credential or contact/location data.
            yield Reference("attachment", event_id, kind)
            break


def parse(payload: dict, account: str) -> list[Inbound]:
    msg = _obj(_obj(payload).get("message"))
    user, chat = _obj(msg.get("from")), _obj(msg.get("chat"))
    sender, event_id = _id(user.get("id")), _id(msg.get("message_id"))
    if (type(account) is not str or not account or not event_id or not sender or sender == account
            or user.get("is_bot") is not False or chat.get("type") != "private"
            or _id(chat.get("id")) != sender or any(k in msg for k in (
                "sender_chat", "sender_business_bot", "business_connection_id", "guest_query_id",
                "ephemeral_message_id", "is_automatic_forward", "is_from_offline"))):
        return []
    date = msg.get("date", 0)
    if type(date) is not int or not 0 <= date <= 253402300799:
        return []
    text = _text(msg)
    refs = list(_references(msg, event_id, account))
    if any(key in msg for key in ("forward_origin", "forward_from", "forward_from_chat",
                                  "forward_date", "forward_sender_name", "forward_from_message_id")):
        origin = _obj(msg.get("forward_origin"))
        key = _source(origin) if origin.get("type") == "channel" else ""
        refs.append(Reference("share", key, text[:1000]))
        text = ""
    if not text and not any(ref.kind in ("attachment", "share", "story") for ref in refs):
        return []  # service update, e.g. a pinned message
    parent = _obj(_obj(msg.get("reply_to_message")).get("from"))
    return [Inbound(event_id, sender, text, date, references=tuple(refs),
                    plain_text=msg.get("text") == text and _id(parent.get("id")) != sender)]
