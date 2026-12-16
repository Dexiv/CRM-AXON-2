"""One HTTPS attempt for one approved private text. No retries or redirects."""
from http.client import HTTPSConnection
import json
import re

from architecture.profiles.validator import unique_object


class Rejected(Exception):
    """Local rejection, connection never opened, or explicit remote refusal."""


class Unknown(Exception):
    """May have reached the provider. Reconcile instead of automatically resending."""


_ID = re.compile(r"[1-9][0-9]{0,39}")
_BSUID = re.compile(r"[A-Z]{2}\.(?:ENT\.)?[A-Za-z0-9]{1,128}")
_LIMIT = 65536


def fits(provider, text):
    return (type(text) is str and len(text) <= 4096
            and (provider != "instagram" or len(text.encode()) <= 1000))


def _request(provider, account, token, version, recipient, text):
    if (not all(type(x) is str for x in (provider, account, token, recipient, text))
            or not _ID.fullmatch(account) or not text.strip() or "\x00" in text
            or len(text) > 4096 or not 1 <= len(token) <= 8192):
        raise Rejected("invalid_request")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if provider == "telegram":
        if not _ID.fullmatch(recipient) or not re.fullmatch(account + r":[A-Za-z0-9_-]+", token):
            raise Rejected("invalid_telegram_config")
        return ("api.telegram.org", f"/bot{token}/sendMessage", headers,
                {"chat_id": recipient, "text": text})
    if (type(version) is not str or not re.fullmatch(r"v[1-9][0-9]\.[0-9]", version)
            or not re.fullmatch(r"[A-Za-z0-9_~+./=-]+", token)):
        raise Rejected("invalid_meta_config")
    path = f"/{version}/{account}/messages"
    headers["Authorization"] = "Bearer " + token
    if provider == "instagram":
        if not _ID.fullmatch(recipient) or not fits(provider, text):
            raise Rejected("invalid_instagram_request")
        body = {"recipient": {"id": recipient}, "message": {"text": text}}
        return "graph.instagram.com", path, headers, body
    if provider == "whatsapp":
        if _BSUID.fullmatch(recipient):
            target = {"recipient": recipient}
        elif re.fullmatch(r"[1-9][0-9]{0,14}", recipient):
            target = {"to": recipient}
        else:
            raise Rejected("invalid_whatsapp_recipient")
        body = {"messaging_product": "whatsapp", "recipient_type": "individual", **target,
                "type": "text", "text": {"body": text}}
        return "graph.facebook.com", path, headers, body
    raise Rejected("unsupported_provider")


def _telegram_receipt(data, recipient, account):
    if data.get("ok") is False and "result" not in data:
        raise Rejected("request_refused")
    result = data.get("result")
    if (data.get("ok") is not True or type(result) is not dict
            or {"error", "error_code", "messages", "message_id"} & data.keys()):
        raise Unknown("conflicting_receipt")
    key = result.get("message_id")
    if type(key) is not int or not 0 < key < 2**63:
        raise Unknown("invalid_message_id")
    if "chat" in result:
        chat = result["chat"]
        if (type(chat) is not dict or type(chat.get("id")) is not int or str(chat["id"]) != recipient
                or chat.get("type", "private") != "private"):
            raise Unknown("recipient_mismatch")
    if "from" in result:
        bot = result["from"]
        if (type(bot) is not dict or type(bot.get("id")) is not int
                or str(bot["id"]) != account or bot.get("is_bot") is not True):
            raise Unknown("sender_mismatch")
    return str(key)


def _whatsapp_receipt(data, recipient):
    if data.get("messaging_product", "whatsapp") != "whatsapp":
        raise Unknown("product_mismatch")
    contacts = data.get("contacts")
    if "contacts" in data:
        if type(contacts) is not list or len(contacts) != 1 or type(contacts[0]) is not dict:
            raise Unknown("invalid_recipient")
        contact = contacts[0]
        # Compare like identifiers only. A phone number and a business-scoped
        # ID are not interchangeable evidence of identity.
        if _BSUID.fullmatch(recipient):
            if contact.get("input") != recipient or contact.get("user_id", recipient) != recipient:
                raise Unknown("recipient_mismatch")
        elif contact.get("input") not in (recipient, "+" + recipient):
            # wa_id may be normalized differently from the submitted phone.
            raise Unknown("recipient_mismatch")
    rows = data.get("messages")
    if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
        raise Unknown("invalid_message_id")
    row = rows[0]
    if row.get("message_status", "accepted") != "accepted" or "error" in row:
        raise Unknown("unconfirmed_status")
    return row.get("id")


def _invalid_number(value):
    raise Unknown("invalid_receipt")


def _receipt(provider, response, recipient, account):
    if 400 <= response.status < 500 and response.status != 408:
        raise Rejected("request_refused")
    if not 200 <= response.status < 300:
        raise Unknown("unconfirmed_status")
    raw = response.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise Unknown("oversized_receipt")
    data = json.loads(raw, object_pairs_hook=unique_object, parse_constant=_invalid_number)
    if type(data) is not dict:
        raise Unknown("invalid_receipt")
    if provider == "telegram":
        return _telegram_receipt(data, recipient, account)
    if "error" in data:
        if type(data["error"]) is not dict or "message_id" in data or "messages" in data:
            raise Unknown("conflicting_receipt")
        raise Rejected("request_refused")
    if data.get("recipient_id", recipient) != recipient:
        raise Unknown("recipient_mismatch")
    if ("message_id" in data and "messages" in data) or data.get("success", True) is not True:
        raise Unknown("conflicting_receipt")
    if provider == "instagram":
        key = data.get("message_id")
    else:
        key = _whatsapp_receipt(data, recipient)
    if type(key) is not str or not re.fullmatch(r"[A-Za-z0-9_.:=+/\-]{1,256}", key) or "://" in key:
        raise Unknown("invalid_message_id")
    return key


def send(*, provider: str, account: str, token: str, version: str, recipient: str, text: str) -> str:
    """Return a provider message ID, never a guarantee of delivery or reading."""
    try:
        host, path, headers, payload = _request(provider, account, token, version, recipient, text)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    except UnicodeError:
        raise Rejected("invalid_utf8") from None

    conn = None
    attempted = False
    try:
        conn = HTTPSConnection(host, timeout=10)
        conn.set_debuglevel(0)
        conn.connect()  # DNS, TCP and verified TLS before giving the socket any request bytes
        attempted = True
        conn.request("POST", path, body=body, headers=headers)
        return _receipt(provider, conn.getresponse(), recipient, account)
    except (Unknown, Rejected):
        raise
    except Exception:
        # HTTP errors can include secrets from the Telegram path or response body.
        # Do not expose the original exception to the queue or the API.
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
    if attempted:
        raise Unknown("unconfirmed_send")
    raise Rejected("connection_failed")
