"""Read-only preview of own Instagram media. No files, uploads or background sync."""
import http.client
import json
import re
from urllib.parse import urlencode


_HOST = "graph.instagram.com"
_FIELDS = "id,media_type,permalink"
_LIMIT = 25
_PAGES = 4
_MAX_BYTES = 512 * 1024


class MediaError(RuntimeError):
    """Provider failure with a fixed diagnostic free of response bodies and credentials."""


def _page(path, token, host):
    # HTTPSConnection verifies host and certificate, has no redirect handler
    # and does not read proxy settings or credentials from the environment.
    conn = http.client.HTTPSConnection(host, timeout=5)
    conn.set_debuglevel(0)
    try:
        conn.request("GET", path, headers={"Authorization": "Bearer " + token,
                                           "Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise MediaError("instagram_http_error")
        content = response.read(_MAX_BYTES + 1)
        if len(content) > _MAX_BYTES:
            raise MediaError("instagram_response_limit")
        payload = json.loads(content.decode("utf8"))
        if (type(payload) is not dict or "error" in payload or type(payload.get("data")) is not list
                or len(payload["data"]) > _LIMIT):
            raise MediaError("instagram_invalid_response")
        return payload
    finally:
        conn.close()


def _normalize(row, kind):
    if type(row) is not dict or type(row.get("id")) is not str or not re.fullmatch(
            r"[1-9][0-9]{0,63}", row["id"]):
        raise MediaError("instagram_invalid_media")
    media_type = row.get("media_type")
    product = row.get("media_product_type")
    if media_type not in ("IMAGE", "VIDEO", "CAROUSEL_ALBUM"):
        raise MediaError("instagram_invalid_media")
    if kind == "story":
        if product not in ("STORY", None):
            raise MediaError("instagram_invalid_media")
    elif product == "REELS":
        kind = "reel"
    elif product not in ("FEED", None):
        raise MediaError("instagram_invalid_media")
    # The Instagram Login API does not promise caption or media_product_type.
    # Preserve provenance when accessible descriptive text is the only option.
    source = "caption" if row.get("caption") else "alt_text"
    caption = row.get(source) or ""
    if type(caption) is not str or "\x00" in caption:
        raise MediaError("instagram_invalid_media")
    # Deliberately omit links embedded in user text. Keep only a public
    # Instagram permalink stripped of tracking parameters and fragments.
    caption = re.sub(r"https?://\S+", "", caption, flags=re.I).strip()
    link = row.get("permalink")
    path = re.split(r"[?#]", link, maxsplit=1)[0] if type(link) is str else ""
    if not re.fullmatch(r"https://(?:www\.)?instagram\.com/(?:(?:p|reel|tv)/[\w-]{1,128}|stories/[\w.]{1,64}/[0-9]{1,64})/?", path):
        path = ""
    if kind == "post" and product is None and "/reel/" in path:
        kind = "reel"
    return {"key": row["id"], "kind": kind, "caption": caption, "media_type": media_type,
            "caption_source": source if caption else "", "permalink": path}


def fetch_media(account: str, token: str, version: str, kind: str, *, facebook_login=False) -> list[dict]:
    """Return at most 100 media rows. The caller owns account access and approval."""
    if (type(account) is not str or not re.fullmatch(r"[1-9][0-9]{0,63}", account)
            or type(version) is not str or not re.fullmatch(r"v[1-9][0-9]{0,2}\.0", version)
            or type(token) is not str or not re.fullmatch(r"[!-~]{1,4096}", token)
            or kind not in ("post", "story")):
        raise ValueError("instagram_config")
    edge = "media" if kind == "post" else "stories"
    params = {"fields": _FIELDS + (",alt_text" if kind == "post" else ""), "limit": _LIMIT}
    if facebook_login:
        params["fields"] = _FIELDS + ",caption,media_product_type"
    seen = set()
    rows = {}
    for _ in range(_PAGES):
        path = f"/{version}/{account}/{edge}?" + urlencode(params)
        try:
            payload = _page(path, token, "graph.facebook.com" if facebook_login else _HOST)
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            raise MediaError("instagram_unavailable") from None
        for item in payload["data"]:
            row = _normalize(item, kind)
            rows.setdefault(row["key"], row)
        paging = payload.get("paging", {})
        if type(paging) is not dict:
            raise MediaError("instagram_invalid_paging")
        if not paging.get("next"):
            break
        # Never follow paging.next. Rebuild every request using only the cursor.
        cursors = paging.get("cursors")
        after = cursors.get("after") if type(cursors) is dict else None
        if type(after) is not str or not 1 <= len(after) <= 2048 or after in seen:
            raise MediaError("instagram_invalid_paging")
        seen.add(after)
        params["after"] = after
    return list(rows.values())
