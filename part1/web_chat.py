"""Web chat of a website visitor (plan of the channels, 2.3): the page and its one public read.

The visitor's page (dist/chat.html, a second Vite entry, src/chat/) talks only to the core's own guest API:
POST chats with an opening key bound to the browser, the guest's `message`, `quote`, `accept` and `handoff` with
X-Chat-Token, GET chats/<id>?case_id=&after= for the history, draft-access `end_session`. Part 1 adds:
- the page itself (lab_urls.chat_page, `part1/chat.html`);
- GET api/<slug>/part1/web-chat?profile=hotel|sport: the greeting the page shows as the first assistant bubble.
  Public and read-only, like the core's POST chats it needs no sign-in. It returns only the rendered text: the
  newest greeting an administrator saved for a channel of this profile (channel_greeting, the Telegram /start
  greeting; also of a switched-off channel: the text was written for guests anyway), else the profile's default.
  No internal ids, authors, channels or other data of the organization; an unknown or disabled organization
  and an unpublished profile answer 404. An opt-in `include=property` adds the public case-study guide for
  the seeded hotel only, or null. The legacy payload is unchanged when this parameter is absent.

The greeting is not written into the conversation: the core opens a chat with the visitor's first message, so a
visit without a message leaves nothing in the database. Staff see the dialogue from the visitor's first message.
"""
from architecture.profiles.validator import require

from channel_greeting import DEFAULT_TEXT, PLACEHOLDER, TOPIC, render
from nomad_guide import fixture_enabled, public_guide

PROFILES = ("hotel", "sport")
DEFAULTS = {
    "hotel": DEFAULT_TEXT,
    "sport": (f"Здравствуйте! Я ИИ-ассистент {PLACEHOLDER}. Помогу подобрать занятие или абонемент и рассчитать "
              "стоимость. Чем могу помочь?"),
}


def parse_query(query) -> str:
    """Exactly one profile. The optional public guide explicitly opts into the extended response."""
    require(set(query.keys()) <= {"profile", "include"}, "query")
    include = query.getlist("include")
    require(include == [] or include == ["property"], "include")
    values = query.getlist("profile")
    require(len(values) == 1 and values[0] in PROFILES, "profile")
    return values[0]


def greeting_for(code: str, saved: str | None, organization: str) -> str:
    return render(saved if saved is not None else DEFAULTS[code], organization)


def public_greeting(request, tenant) -> dict:
    """Read-only guest endpoint. Validate the published profile before adding any property information."""
    from axon.models import Audit, Channel, Profile
    code = parse_query(request.GET)
    Profile.objects.get(tenant=tenant, code=code, active__isnull=False)
    channels = [str(pk) for pk in Channel.objects.filter(tenant=tenant, profile__code=code).values_list("pk", flat=True)]
    saved = None
    if channels:
        saved = (Audit.objects.filter(tenant=tenant, topic=TOPIC, payload__channel__in=channels)
                 .order_by("-created_at", "-id").values_list("payload__text", flat=True).first())
    payload = {"text": greeting_for(code, saved, tenant.name)}
    if request.GET.getlist("include"):
        payload["property"] = public_guide(tenant.slug, code, fixture=fixture_enabled())
        from stand_channels import model_capability
        payload.update(model_capability(tenant))
        # Guide-only describes the seeded hotel page, not every organization.
        # Other profiles have no guide to render; retain their local thread and
        # honest no-provider disclosure in an offline stand.
        if payload.get("chatMode")=="guide-only" and payload["property"] is None:
            payload.update(chatMode="normal",provider="unavailable",providerName=None)
        # Preserve authored greetings and the legacy no-include API. In the real
        # web-only entry, default copy cannot claim a model is configured if none is.
        import os
        if saved is None and (os.getenv("LAB_WEB_ONLY")=="1" or os.getenv("LAB_NO_INTEGRATIONS")=="1") and payload["provider"]!="configured":
            payload["text"]=("Здравствуйте! Здесь можно проверить сведения, наличие и учебные варианты проживания; "
                             "при необходимости передать вопрос сотруднику." if code=="hotel" else
                             "Здравствуйте! Здесь можно ознакомиться с услугами и передать вопрос сотруднику.")
        if saved is None:
            from channel_greeting import render
            if payload["provider"]=="configured":
                ky=("Саламатсызбы! Мен {организация} ИИ-жардамчысымын. Бөлмөлөр жана эсеп боюнча жардам берем."
                    if code=="hotel" else "Саламатсызбы! Мен {организация} ИИ-жардамчысымын. Кызматты тандоого жардам берем.")
                en=("Hello! I am the {organization} AI assistant. I can help you with rooms and estimates."
                    if code=="hotel" else "Hello! I am the {organization} AI assistant. I can help you choose a service.")
                ky=render(ky,tenant.name)
                en=en.replace("{organization}",tenant.name)
            else:
                ky=("Саламатсызбы! Бул жерде маалыматты, бош бөлмөлөрдү жана окуу варианттарын текшерип, суроону кызматкерге өткөрө аласыз."
                    if code=="hotel" else "Саламатсызбы! Кызматтарды көрүп, сурооңузду кызматкерге өткөрө аласыз.")
                en=("Hello! Check information, availability and training options, or send your question to staff."
                    if code=="hotel" else "Hello! Explore services or send your question to staff.")
            payload["greetings"]={"ru":payload["text"],"ky":ky,"en":en}
    return payload


def availability_preview(request, data, tenant):
    """Stateless local guest lookup; URL wrapper enforces POST/JSON/tenant RLS and CSRF."""
    import hashlib
    from django.conf import settings
    from django.core.exceptions import ObjectDoesNotExist
    from django.utils import timezone
    from axon.guest_availability import MAX_TEXT, _read_tool, _stay_tool, respond, respond_query
    from axon.models import Profile
    from axon.http_security import guest_preview
    from nomad_guide import is_case_study
    require(not request.GET and "profile" in data and (("text" in data) != ("query" in data)) and
            set(data) <= {"profile","text","query","language","context_token"}, "body")
    require(data.get("language") is None or data["language"] in ("ru","en","ky"),"language")
    require("context_token" not in data or "text" in data,"context")
    if (data["profile"] != "hotel" or not getattr(settings, "AXON_GUEST_AVAILABILITY", False)
            or not is_case_study(tenant.slug, "hotel", fixture=fixture_enabled())):
        raise ObjectDoesNotExist
    if "text" in data:
        require(type(data["text"]) is str and 0 < len(data["text"].strip()) <= MAX_TEXT and len(data["text"]) <= MAX_TEXT,"text")
    Profile.objects.get(tenant=tenant, code="hotel", active__isnull=False)
    guest_preview(request,tenant)
    from django.core import signing
    from django.middleware.csrf import get_token
    # get_token produces a random masked value each call, so bind to the stable
    # secret read by the CSRF middleware, not the public rotating mask.
    get_token(request)
    secret=str(request.META.get("CSRF_COOKIE",""))
    require(bool(secret),"csrf")
    scope=hashlib.sha256((str(tenant.pk)+":"+secret).encode()).hexdigest()
    context=None
    if "context_token" in data:
        token=data["context_token"]
        require(isinstance(token,str) and 0<len(token)<=1800,"context")
        try:
            value=signing.loads(token,salt="axon.concierge.v1",max_age=900)
        except signing.BadSignature:
            raise ValueError("context_expired") from None
        require(type(value) is dict and value.get("scope")==scope and type(value.get("slots")) is dict,"context")
        context=value["slots"]

    if "text" in data:
        from nomad_guide import lookup_demo
        faq=lookup_demo(tenant,data["text"])
        if faq:
            body,citation=faq
            return {"decision":"information","reply":body,"source":"reviewed_faq","checked_at":None,
                    "knowledge":{"key":citation["key"],"number":citation["number"]},"missing":[]}

    args={"today":timezone.localdate(),"now":timezone.now(),
          "lookup":_read_tool(tenant),"offer":_stay_tool(tenant)}
    if "query" in data:
        result=respond_query(data["query"],locale=data.get("language") or "ru",**args)
    else:
        result=respond(data["text"],locale=data.get("language"),context=context,**args)
    if result is None:
        locale=data.get("language","ru")
        text={"ru":"Это помощник по наличию. Укажите даты заезда и выезда, число гостей и при желании категорию.",
              "en":"This is an availability assistant. Enter check-in, check-out, guest count and optionally a category.",
              "ky":"Бул бош бөлмөлөрдү текшерүүчү жардамчы. Келүү жана кетүү даталарын, конок санын жана кааласаңыз категорияны жазыңыз."}
        return {"decision":"clarify","source":"none","checked_at":None,"missing":["arrival","departure","guests"],
                "reply":text.get(locale,text["ru"])}
    view={k:result[k] for k in ("decision","reply","source","checked_at","missing")}
    if result.get("details"):
        view["details"]=result["details"]
    if result.get("rate_preference"):
        view["rate_preference"]=result["rate_preference"]
    if result.get("package_question"):
        view["package_question"]=True
    if result.get("data_as_of"):
        view["data_as_of"]=result["data_as_of"]
    if result["context"] is not None:
        view["context_token"]=signing.dumps({"scope":scope,"slots":result["context"]},salt="axon.concierge.v1")
    return view
