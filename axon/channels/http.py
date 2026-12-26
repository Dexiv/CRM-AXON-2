"""Management endpoints and signed webhook ingress. Never run a model on callback."""
import hashlib
import hmac
import os
import re
from dataclasses import asdict
from datetime import datetime, timezone as utc

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, RequestDataTooBig
from django.db import IntegrityError, connection, transaction
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from architecture.profiles.validator import keys, require
from ..core.common import Conflict
from ..core.limits import MESSAGE_CHARS
from ..models import (Audit, Channel, ChannelInput, ChannelSource,
                      Organization, Profile)
from ..views import endpoint, member, read_json
from .config_revision import expected, settings_token


PROVIDERS = ("instagram", "telegram", "whatsapp")
SOURCES = ("story", "post", "reel", "ad")


def setting(channel, name):
    # The credential slot is selected by the server, never by a caller-provided environment key.
    return os.getenv(f"AXON_CHANNEL_{channel.pk.hex.upper()}_{name}", "")


def scope(slug):
    org = Organization.objects.get(slug=slug, enabled=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('axon.tenant_id',%s,true)", [str(org.pk)])
    return org


def describe(channel, tenant, actor):
    return {"id": channel.pk, "provider": channel.provider, "account": channel.account,
            "profile": channel.profile.code, "enabled": channel.enabled,
            "review_topics": channel.review_topics, "guest_choices": channel.guest_choices,
            "collect_seconds": channel.collect_seconds,
            "revision": settings_token(channel, actor),
            "callback": reverse("channel_hook", args=[tenant.slug, channel.pk]),
            "verification_configured": bool(setting(channel, "SECRET")),
            "token_configured": bool(setting(channel, "TOKEN"))}


def _audit_settings(actor, channel, topic):
    Audit.objects.create(tenant_id=channel.tenant_id, actor=actor, topic=topic,
                         payload={"id": str(channel.pk), "enabled": channel.enabled,
                                  "review_topics": channel.review_topics,
                                  "guest_choices": channel.guest_choices,
                                  "collect_seconds": channel.collect_seconds,
                                  "choice_epoch": channel.choice_epoch})


@endpoint("GET", "POST")
def channels(request, data, tenant):
    actor = member(request, tenant, admin=True)
    if request.method == "GET":
        return {"channels": [describe(ch, tenant, actor) for ch in
                             Channel.objects.filter(tenant=tenant).select_related("profile")]}
    keys(data, ("provider", "account", "profile"), "channel")
    require(data["provider"] in PROVIDERS and type(data["account"]) is str and
            re.fullmatch(r"[1-9][0-9]{0,39}", data["account"]) and
            type(data["profile"]) is str, "channel")
    profile = Profile.objects.get(tenant=tenant, code=data["profile"], active__isnull=False)
    if not (settings.LOCAL and settings.AXON_FIXTURES):
        authorized = os.getenv(f"AXON_ACCOUNTS_{tenant.pk.hex.upper()}", "").split(",")
        if data["provider"] + "/" + data["account"] not in authorized:
            raise PermissionDenied
    try:
        with transaction.atomic():
            row = Channel.objects.create(tenant=tenant, provider=data["provider"],
                                         account=data["account"], profile=profile, enabled=False)
    except IntegrityError:
        raise Conflict("account_unavailable") from None
    _audit_settings(actor, row, "channel.created")
    return describe(row, tenant, actor)


@endpoint("POST")
def toggle(request, data, tenant, channel_id):
    actor = member(request, tenant, admin=True)
    keys(data, {"enabled"} | (data.keys() & {"review_topics", "guest_choices", "collect_seconds",
                                               "expected_revision"}), "enabled")
    for name, value in data.items():
        if name == "expected_revision":
            continue
        if name == "collect_seconds":
            require(type(value) is int and 0 <= value <= 5, name)
        else:
            require(type(value) is bool, name)
    row = Channel.objects.select_for_update().get(tenant=tenant, id=channel_id)
    expected(data, settings_token(row, actor), "stale_channel_config")
    if data["enabled"]:
        secret = setting(row, "SECRET")
        require(len(secret) >= 16 and secret.isascii(), "missing_credentials")
        if row.provider == "telegram":
            require(re.fullmatch(r"[A-Za-z0-9_-]{16,256}", secret), "telegram_secret")
        else:
            verify = setting(row, "VERIFY")
            require(len(verify) >= 16 and verify.isascii() and secret != verify, "verify_token")
    guest_choices = data.get("guest_choices", row.guest_choices)
    # A later re-enable must never restore an outstanding choice.
    if guest_choices != row.guest_choices or (row.enabled and not data["enabled"]):
        row.choice_epoch += 1
    row.enabled = data["enabled"]
    row.guest_choices = guest_choices
    row.review_topics = data.get("review_topics", row.review_topics)
    row.collect_seconds = data.get("collect_seconds", row.collect_seconds)
    row.save(update_fields=["enabled", "review_topics", "guest_choices", "choice_epoch", "collect_seconds"])
    _audit_settings(actor, row, "channel.enabled")
    row.refresh_from_db(fields=["config_revision"])  # trigger-generated in this transaction
    return describe(row, tenant, actor)


@endpoint("GET", "POST")
def sources(request, data, tenant, channel_id):
    actor = member(request, tenant, admin=True)
    channel = Channel.objects.select_for_update().get(tenant=tenant, id=channel_id)
    rows = ChannelSource.objects.filter(tenant=tenant, channel=channel)
    if request.method == "GET":
        offset = int(request.GET.get("offset", 0))
        require(0 <= offset < 10**7, "offset")
        return {"sources": list(rows.order_by("-updated_at", "-id").values(
            "kind", "key", "summary", "updated_at", "expires_at")[offset:offset+200])}
    if "items" in data:
        keys(data, ("items",), "sources")
        require(type(data["items"]) is list and 1 <= len(data["items"]) <= 100, "batch")
        items = [approve(actor, channel, row) for row in data["items"]]
        require(len({r["source"] for r in items}) == len(items), "duplicate_source")
        return {"items": items}
    return approve(actor, channel, data)


def approve(actor, channel, data):
    tenant = channel.tenant
    keys(data, ("kind", "key", "summary", "expires_at"), "source")
    require(data["kind"] in SOURCES and type(data["key"]) is str
            and re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", data["key"]), "source_id")
    text = data["summary"]
    require(type(text) is str and text.strip() and text.isprintable() and len(text) <= 2000, "summary")
    expiry = data["expires_at"]
    if expiry is not None:
        require(type(expiry) is str, "expiry")
        expiry = parse_datetime(expiry)
        require(expiry and timezone.is_aware(expiry), "expiry")
    row, _ = ChannelSource.objects.update_or_create(tenant=tenant, channel=channel, key=data["key"], kind=data["kind"],
                                   defaults={"summary": text, "approved_by": actor, "expires_at": expiry})
    Audit.objects.create(tenant=tenant, actor=actor, topic="channel.source",
                         payload={"source": str(row.id), "channel": str(channel.pk),
                                  "digest": hashlib.sha256(text.encode()).hexdigest()})
    return {"source": row.id, "updated_at": row.updated_at}


@endpoint("GET")
def inbox(request, data, tenant, channel_id):
    from .choices import annotate_review
    member(request, tenant, admin=True)
    if "X-Chat-Token" in request.headers:
        raise PermissionDenied
    channel = Channel.objects.get(tenant=tenant, id=channel_id)
    rows = ChannelInput.objects.filter(tenant=tenant, channel=channel)
    if "state" in request.GET:
        state = request.GET["state"]
        require(state in ("queued", "processing", "review", "done", "failed", "control"), "state")
        rows = rows.filter(state=state)
    offset = int(request.GET.get("offset", 0))
    require(0 <= offset <= 10**7, "offset")
    events = list(rows.order_by("-created_at", "-arrival", "-id").values(
        "id", "kind", "state", "public", "refs", "occurred_at", "thread__conversation_id",
        "body", "thread_id", "case_id", "group_head_id", "arrival")[offset:offset+100])
    annotate_refs(channel, events)
    annotate_review(channel, events)
    for event in events:
        if event["state"] == "control":
            event["body"], event["refs"] = "", []
    return {"events": events}


def annotate_refs(channel, events):
    from .choices import CODE
    from .context import source_digest
    # One bounded lookup for staff. Never expose a summary for a different or expired source.
    ids = {r["key"] for event in events for r in event["refs"] if r["key"]}
    records = ChannelSource.objects.filter(tenant_id=channel.tenant_id, channel=channel, key__in=ids)
    now = timezone.now()
    labels = {(s.kind, s.key): (s.summary, source_digest(s)) for s in records if not s.expires_at or s.expires_at > now}
    for event in events:
        for ref in event["refs"]:
            if ref["kind"] == "message" and CODE.search(ref.get("excerpt", "")):
                ref["excerpt"] = ""
            kind = "post" if ref["kind"] == "share" else ref["kind"]
            if (kind, ref["key"]) in labels:
                summary, current = labels[kind, ref["key"]]
                if ref.get("version") == current:
                    ref["approved_summary"] = summary
                else:
                    ref["source_review"] = True


def authenticated(request, channel):
    secret = setting(channel, "SECRET")
    if not secret or len(secret) < 16:
        return False
    if channel.provider == "telegram":
        actual = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        expected = secret
    else:
        expected = "sha256=" + hmac.digest(secret.encode(), request.body, "sha256").hex()
        actual = request.headers.get("X-Hub-Signature-256", "")
    return hmac.compare_digest(expected.encode(), actual.encode())


def external_key(channel, sender, key):
    return f"{sender}:{key}" if channel.provider == "telegram" else key


def ingest(channel, payload):
    from . import instagram, telegram, whatsapp
    from .choices import consume, resolve_batch
    from .attention import continuations
    from .context import PUBLICATIONS, source_digest
    adapter = {"instagram": instagram, "telegram": telegram, "whatsapp": whatsapp}[channel.provider]
    incoming = adapter.parse(payload, channel.account)
    require(len(incoming) <= 200, "batch")
    # Pin approval at authenticated intake, including absence of approval. A
    # replay compares provider data only and cannot refresh the original pin.
    ids = {r.key for event in incoming for r in event.references if r.kind in PUBLICATIONS and r.key}
    sources = ChannelSource.objects.filter(tenant_id=channel.tenant_id, channel=channel, key__in=ids)
    versions = {(s.kind, s.key): source_digest(s) for s in sources}
    # The webhook already holds the channel lock. UUIDs and provider clocks
    # cannot break ties between texts received in one signed envelope.
    last = (ChannelInput.objects.filter(tenant_id=channel.tenant_id, channel=channel, arrival__gt=0)
            .order_by("-arrival").values_list("arrival", flat=True).first() or 0)
    pending, selections = [], []
    for event in incoming:
        eid = external_key(channel, event.sender, event.event_id)
        if event.public:
            eid = "comment:" + eid
        require(0 < len(eid) <= 256 and 0 < len(event.sender) <= 200 and
                len(event.text) <= MESSAGE_CHARS and len(event.references) <= 32, "bounds")
        when = datetime.fromtimestamp(event.timestamp, tz=utc.utc) if event.timestamp else None
        values = dict(sender=event.sender, body=event.text, occurred_at=when,
                      kind=event.kind, refs=[asdict(r) for r in event.references],
                      public=event.public, state="done" if event.public else "queued")
        for ref in values["refs"]:
            if ref["kind"] in PUBLICATIONS:
                kind = "post" if ref["kind"] == "share" else ref["kind"]
                ref["version"] = versions.get((kind, ref["key"]), "")
        row, created = ChannelInput.objects.get_or_create(
            tenant_id=channel.tenant_id, channel=channel, external_id=eid,
            defaults={**values, "arrival": last + 1, "plain_text": event.plain_text})
        if created:
            last += 1
        if created and not row.public:
            choice = consume(channel, row, event.plain_text)
            if choice:
                selections.append(choice)
            if row.state == "queued":
                pending.append(row)
        if not created:
            original = [{k: v for k, v in r.items() if k != "version"} for r in row.refs]
            if (row.arrival and row.plain_text != event.plain_text) or original != [asdict(r) for r in event.references] or any(
                    getattr(row, k) != values[k] for k in ("sender", "body", "kind", "public")):
                raise Conflict("event_collision")
    resolve_batch(channel, selections)
    continuations(channel, pending)


@csrf_exempt
@never_cache
@require_http_methods(["GET", "POST"])
def hook(request, slug, channel_id):
    # No cookie-based identity. All writes require the channel-specific signature/token.
    try:
        with transaction.atomic():
            tenant = scope(slug)
            channel = Channel.objects.get(tenant=tenant, pk=channel_id, enabled=True)
            if request.method == "GET":
                verify = setting(channel, "VERIFY")
                if (channel.provider == "telegram" or not verify
                        or request.GET.get("hub.mode") != "subscribe"
                        or not hmac.compare_digest(request.GET.get("hub.verify_token", "").encode(),
                                                   verify.encode())):
                    raise PermissionDenied
                challenge = request.GET.get("hub.challenge", "")
                require(bool(challenge) and len(challenge) <= 256, "challenge")
                return HttpResponse(challenge, content_type="text/plain")
            if not authenticated(request, channel):
                raise PermissionDenied
            channel = Channel.objects.select_for_update().get(tenant=tenant, pk=channel_id, enabled=True)
            ingest(channel, read_json(request))
            return JsonResponse({"ok": True})
    except (PermissionDenied, ObjectDoesNotExist):
        return HttpResponse(status=403)
    except Conflict:
        return HttpResponse(status=409)
    except RequestDataTooBig:
        return HttpResponse(status=413)
    except (ValueError, RecursionError, OverflowError, OSError, TypeError, KeyError):
        return HttpResponse(status=400)


@never_cache
@require_http_methods(["POST"])
def preview_media(request, slug, channel_id):
    from .media import fetch_media, MediaError
    try:
        data = read_json(request)
        keys(data, ("kind",), "preview")
        with transaction.atomic():
            tenant = scope(slug)
            member(request, tenant, admin=True)
            ch = Channel.objects.get(tenant=tenant, pk=channel_id, provider="instagram", enabled=True)
        fb = setting(ch, "FB_MEDIA_TOKEN")
        result = fetch_media(ch.account, fb or setting(ch, "TOKEN"), setting(ch, "VERSION"),
                             data["kind"], facebook_login=bool(fb))
        with transaction.atomic():
            org = scope(slug)
            member(request, org, admin=True)
            Channel.objects.get(tenant=org, pk=ch.pk, enabled=True)
        return JsonResponse({"media": result})
    except (PermissionDenied, ObjectDoesNotExist):
        return JsonResponse({"error": "denied"}, status=403)
    except (ValueError, RecursionError, RequestDataTooBig):
        return JsonResponse({"error": "invalid_request_or_credentials"}, status=400)
    except MediaError:
        return JsonResponse({"error": "provider_unavailable"}, status=502)

