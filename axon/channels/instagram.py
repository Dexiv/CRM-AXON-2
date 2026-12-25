"""Parse authenticated Instagram webhook envelopes. Never dereference media URLs."""
import re

from .base import Inbound, Reference
from ..core.limits import MESSAGE_CHARS


def _obj(value):
    return value if type(value) is dict else {}


def _items(value):
    return (row for row in value if type(row) is dict) if type(value) is list else ()


def _id(value, limit=256):
    # Meta message identifiers can be opaque. Never use URLs, usernames or ref tags.
    if type(value) is int and 0 < value < 10**64:
        return str(value)
    if (type(value) is str and 0 < len(value) <= limit
            and re.fullmatch(r"[A-Za-z0-9_:+./=-]+", value) and "://" not in value):
        return value
    return ""


def _seconds(value):
    if type(value) is not int or value <= 0:
        return 0
    if value >= 10**12:
        value //= 1000
    return value if value <= 253402300799 else 0


def _text(value):
    if type(value) is not str or len(value) > MESSAGE_CHARS or "\x00" in value:
        return None
    # Signed URLs can also be pasted in a caption. Keep the surrounding words only.
    return re.sub(r"https?://[^\s?]+\?\S*", "", value, flags=re.I).strip()


def _attachment(item):
    payload = _obj(item.get("payload"))
    kind = item.get("type")
    if kind == "story_mention":
        return Reference("mention", _id(payload.get("story_id")))
    if kind in ("ig_reel", "reel"):
        return Reference("reel", _id(payload.get("video_id")) or _id(payload.get("ig_post_media_id")))
    post = _id(payload.get("ig_post_media_id"))
    if kind == "ig_post" or (kind == "share" and "ig_post_media_id" in payload):
        return Reference("post", post)
    if kind == "share":
        return Reference("share", _id(payload.get("media_id")))
    return Reference("attachment", _id(payload.get("attachment_id")))


def _references(event, message):
    reply = _obj(message.get("reply_to"))
    if reply.get("is_self_reply", False) is not False:
        # Self replies can quote a customer's earlier input, never a bot question.
        yield Reference("unknown", "")
    elif "reply_to" in message:
        if not ({"story", "mid"} & reply.keys()):
            yield Reference("unknown", "")
        if "story" in reply:
            yield Reference("story", _id(_obj(reply["story"]).get("id")))
        if "mid" in reply:
            key = _id(reply["mid"])
            yield Reference("message", key) if key and key != _id(message["mid"]) else Reference("unknown", "")
    attachments = message.get("attachments", [])
    if type(attachments) is not list:
        yield Reference("unknown", "")
    else:
        for item in attachments:
            yield _attachment(item) if type(item) is dict else Reference("unknown", "")
    for obj in (message, event):
        if "referral" not in obj:
            continue
        ref = _obj(obj["referral"])
        if "ad_id" in ref or ref.get("source") == "ADS":
            yield Reference("ad", _id(ref.get("ad_id")))
        else:
            yield Reference("unknown", "")


def _message(event, account):
    message = _obj(event.get("message"))
    mid = _id(message.get("mid"))
    sender = _id(_obj(event.get("sender")).get("id"), 200)
    recipient = _id(_obj(event.get("recipient")).get("id"), 200)
    if not mid or not sender or sender == account or recipient != account:
        return None
    if ("admin_text" in message or "handoff_reason" in message
            or any(message.get(key, False) is not False for key in
                   ("is_echo", "is_deleted", "is_self", "is_unsupported"))):
        return None
    body = _text(message.get("text", ""))
    refs = tuple(dict.fromkeys(_references(event, message)))
    if body is None or not (body or refs):
        return None
    return Inbound(mid, sender, body, _seconds(event.get("timestamp")), references=refs,
                   plain_text=body == message.get("text", "").strip() and "quick_reply" not in message)


def _comment(change, account, timestamp):
    if change.get("field") not in ("comments", "live_comments"):
        return None
    value = _obj(change.get("value"))
    author = _obj(value.get("from"))
    sender = _id(author.get("id"), 200)
    cid = _id(value.get("id"))
    body = _text(value.get("text"))
    if not body or not cid or not sender or sender in (account, _id(author.get("self_ig_scoped_id"))):
        return None
    media = _obj(value.get("media"))
    product = media.get("media_product_type")
    kind = "reel" if product == "REELS" else "story" if product == "STORY" else "post"
    refs = [Reference(kind, _id(media.get("id")))]
    if ad := _id(media.get("ad_id")):
        refs.append(Reference("ad", ad))
    if original := _id(media.get("original_media_id")):
        refs.append(Reference("post", original))
    if parent := _id(value.get("parent_id")):
        refs.append(Reference("comment", parent))
    return Inbound(cid, sender, body, _seconds(timestamp), kind="comment",
                   references=tuple(dict.fromkeys(refs)), public=True)


def parse(payload: dict, account: str) -> list[Inbound]:
    """Ignore other accounts, malformed individual rows and non-customer events."""
    if (_obj(payload).get("object") != "instagram" or type(account) is not str
            or not _id(account, 200)):
        return []
    result = []
    for entry in _items(payload.get("entry")):
        if _id(entry.get("id"), 200) != account:
            continue
        for event in _items(entry.get("messaging")):
            if item := _message(event, account):
                result.append(item)
        for change in _items(entry.get("changes")):
            if item := _comment(change, account, entry.get("time")):
                result.append(item)
    return result
