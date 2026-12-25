"""Web chat of a website visitor (plan of the channels, 2.3): the page and its one public read.

The visitor's page (dist/chat.html, a second Vite entry, src/chat/) talks only to the core's own guest API:
POST chats with an opening key bound to the browser, the guest's `message`, `quote`, `accept` and `handoff` with
X-Chat-Token, GET chats/<id>?case_id=&after= for the history, draft-access `end_session`. Part 1 adds:
- the page itself (lab_urls.chat_page, `part1/chat.html`);
- GET api/<slug>/part1/web-chat?profile=hotel|sport: the greeting the page shows as the first assistant bubble.
  Public and read-only, like the core's POST chats it needs no sign-in. It returns only the rendered text: the
  newest greeting an administrator saved for a channel of this profile (channel_greeting, the Telegram /start
  greeting; also of a switched-off channel: the text was written for guests anyway), else the profile's default.
  No ids, authors, channels or other data of the organization; an unknown or disabled organization and an
  unpublished profile answer 404.

The greeting is not written into the conversation: the core opens a chat with the visitor's first message, so a
visit without a message leaves nothing in the database. Staff see the dialogue from the visitor's first message.
"""
from architecture.profiles.validator import require

from channel_greeting import DEFAULT_TEXT, PLACEHOLDER, TOPIC, render

PROFILES = ("hotel", "sport")
DEFAULTS = {
    "hotel": DEFAULT_TEXT,
    "sport": (f"Здравствуйте! Я ИИ-ассистент {PLACEHOLDER}. Помогу подобрать занятие или абонемент и рассчитать "
              "стоимость. Чем могу помочь?"),
}


def parse_query(query) -> str:
    """Only `profile`, once, one of PROFILES."""
    require(set(query.keys()) <= {"profile"}, "query")
    values = query.getlist("profile")
    require(len(values) == 1 and values[0] in PROFILES, "profile")
    return values[0]


def greeting_for(code: str, saved: str | None, organization: str) -> str:
    return render(saved if saved is not None else DEFAULTS[code], organization)


def public_greeting(request, tenant) -> dict:
    """GET web-chat?profile=: {"text": greeting}. Anyone may read it (the page is for anonymous visitors)."""
    from axon.models import Audit, Channel, Profile
    code = parse_query(request.GET)
    Profile.objects.get(tenant=tenant, code=code, active__isnull=False)
    channels = [str(pk) for pk in Channel.objects.filter(tenant=tenant, profile__code=code).values_list("pk", flat=True)]
    saved = None
    if channels:
        saved = (Audit.objects.filter(tenant=tenant, topic=TOPIC, payload__channel__in=channels)
                 .order_by("-created_at", "-id").values_list("payload__text", flat=True).first())
    return {"text": greeting_for(code, saved, tenant.name)}
