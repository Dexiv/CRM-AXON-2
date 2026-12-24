"""The universal schema v2 profile of the stand (C01): created and published through AXON's own builder.

The builder views (axon/builder.py: create, then build with save and publish) are called with the
administrator as the request user, so the profile passes the same boundary, validation and model-input
checks as one made in the AXON studio. Nothing here writes a profile directly.
"""
import json

TITLE = "Заявка на мероприятие"

# Field ids and titles avoid the words AXON reserves for private data, except the one private field.
FLOW = {
    "title": TITLE,
    "fields": [
        {"id": "subject", "title": "Тема обращения", "type": "text", "max_length": 300},
        {"id": "format", "title": "Формат", "type": "choice", "values": ["Очно", "Онлайн"]},
        {"id": "participants", "title": "Число участников", "type": "number", "min": 1, "max": 50},
        {"id": "event_date", "title": "Дата мероприятия", "type": "date"},
        {"id": "callback", "title": "Перезвонить", "type": "boolean"},
        {"id": "phone", "title": "Телефон", "type": "text", "max_length": 60},
    ],
    "private": ["phone"],
    "steps": [
        {"id": "details", "title": "Заявка", "when": None,
         "fields": ["subject", "format", "participants", "event_date", "callback"]},
        {"id": "connection", "title": "Связь", "when": {"field": "callback", "equals": True}, "fields": ["phone"]},
    ],
}

ADAPTER_CODES = ("hotel", "sport")


def profile_entries(rows):
    """Profiles offered on the stand: the adapter profiles first, then published schema v2 profiles.

    rows: (code, draft profile section). The adapter profiles keep their place so that the
    default profile after sign-in stays the hotel; a v2 code starts with flow_ and would sort first.
    """
    entries = []
    for code, profile in rows:
        schema = profile.get("schema_version")
        if code in ADAPTER_CODES or schema == 2:
            entries.append({"code": code, "title": profile["title"], "schema": 2 if schema == 2 else 1})
    return sorted(entries, key=lambda e: (e["schema"], e["code"]))


def _call(view, method, user, slug, body=None, **kwargs):
    from django.test import RequestFactory
    factory = RequestFactory()
    if method == "GET":
        request = factory.get("/")
    else:
        request = factory.post("/", data=json.dumps(body, ensure_ascii=False), content_type="application/json")
    request.user = user
    response = view(request, slug=slug, **kwargs)
    payload = json.loads(response.content)
    if response.status_code != 200:
        raise RuntimeError(f"AXON builder refused the stand profile: {response.status_code} {payload}")
    return payload


def create_general(tenant, admin):
    """Create, fill and publish the v2 profile as the administrator. Returns its code."""
    from axon import builder
    code = _call(builder.create, "POST", admin.user, tenant.slug, {"title": TITLE})["code"]
    view = _call(builder.build, "GET", admin.user, tenant.slug, code=code)
    saved = _call(builder.build, "POST", admin.user, tenant.slug,
                  {"action": "save", "revision": view["revision"], "flow": FLOW, "settings": view["settings"]}, code=code)
    published = _call(builder.build, "POST", admin.user, tenant.slug,
                      {"action": "publish", "revision": saved["revision"]}, code=code)
    if published["active"] != 1:
        raise RuntimeError("the v2 profile was not published as version 1")
    return code
