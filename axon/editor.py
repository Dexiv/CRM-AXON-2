"""Admin-only dialogue editor. Business terms and permissions never round-trip via this UI."""
from pathlib import Path
from uuid import uuid4

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from architecture.profiles.validator import keys, require
from . import rehearsal, studio
from .core.common import Conflict, digest
from .core.instructions import public_field
from .core.process import valid
from .models import Profile
from .views import endpoint, member, ProfileError

ROOT = Path(__file__).with_name("editor_ui")
EDITABLE = {"instructions", "field_guidance", "questions", "question_order", "review_changes"}


@require_GET
def shell(request, slug=None, asset="index.html"):
    # Only fixed paths registered in urls.py are served.
    mime = {"index.html": "text/html", "editor.js": "text/javascript", "editor.css": "text/css",
            "builder.js": "text/javascript", "builder.css": "text/css"}
    response = HttpResponse((ROOT / asset).read_bytes(), content_type=mime[asset] + "; charset=utf-8")
    response["Content-Security-Policy"] = ("default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response["Cache-Control"] = "no-store"
    return response


@endpoint("GET")
def profiles(request, data, tenant):
    member(request, tenant, admin=True)
    return {"name": tenant.name, "profiles": [
        {"code": p.code, "title": p.draft["profile"]["title"]}
        for p in Profile.objects.filter(tenant=tenant).order_by("code") if "phrases" not in p.draft]}


def public_specs(config):
    profile = config["profile"]
    private = set(profile.get("private", []))
    return {f["id"]: {k: v for k, v in f.items() if k in
            {"id", "title", "type", "min", "max", "max_length", "values"}}
            for f in profile["fields"] if public_field(f, private)}


def locked(config):
    # Publishing a draft with unseen catalog, form, code or policy edits requires
    # the full profile workflow. Do not let the narrow editor publish it silently.
    return digest({**config, "assistant": {k: v for k, v in config.get("assistant", {}).items()
                                          if k not in EDITABLE}})


def editable_settings(assistant):
    return {"instructions": assistant.get("instructions", "Собирай только данные заявки."),
            "field_guidance": assistant.get("field_guidance", {}),
            "questions": assistant.get("questions", {}),
            "review_changes": assistant.get("review_changes", {}),
            "question_order": assistant.get("question_order", [])}


def describe(obj):
    assistant = obj.draft.get("assistant", {})
    active = obj.active
    specs = public_specs(obj.draft)
    return {"revision": obj.draft_revision, "active": active.number if active else None,
            "publishable": bool(active and locked(obj.draft) == locked(active.config)),
            "published": bool(active and active.digest == digest(obj.draft)),
            "fields": list(specs.values()),
            "lists": list(assistant.get("integer_lists", {})),
            "codes": assistant.get("codes", {}),
            "conditional": [f["id"] for f in obj.draft["profile"]["fields"]
                            if f.get("required") == [] and f["id"] in specs],
            "settings": editable_settings(assistant)}


def configured(obj, settings):
    keys(settings, EDITABLE, "editor.settings")
    guidance = {**obj.draft.get("assistant", {}), **settings}
    config = {**obj.draft, "assistant": guidance}
    studio.validate(obj.code, config)
    return config


def preview(obj, actor, facts, suggested):
    """Use actual pinned turn selection. No language model, rates, sending or durable test data."""
    specs = public_specs(obj.draft)
    require(type(facts) is dict and facts.keys() <= specs.keys()
            and all(valid(specs[k], v) for k, v in facts.items()), "editor.fields")
    require(type(suggested) is str and (not suggested or suggested in specs), "editor.suggested")
    with transaction.atomic():
        try:
            chat, engine, _ = rehearsal.prepare(obj, actor)
            turn = engine(chat, None, {})
            turn.state = turn.restore()
            turn.event_id = str(uuid4())
            turn.now = timezone.now()
            turn.action = "message"
            hint = None
            if facts:
                if turn.priced:
                    facts, hint = studio.service(obj.draft).validated_patch(
                        turn.state, facts, timezone.localdate(turn.now))
                turn.state = turn.project("fields", facts)
            context = turn.context()
            pending = context["missing"]
            turn.next_question = suggested if suggested in pending else ""
            if turn.priced:
                reply = turn.question(pending)
            else:
                from .core.process import requires_handoff
                if requires_handoff(turn.profile, turn.state):
                    return {"simulation": True, "asked": None, "reply": "", "secure": False,
                            "pending": [], "step": turn.state.stage, "handoff": True}
                turn.prompt()
                reply = turn.extra.get("reply")
            asked = turn.trace.get("asked")
            if asked not in specs:
                asked = None
            return {"simulation": True, "asked": asked,
                    "step": turn.trace.get("collection_stage") if turn.priced else turn.state.stage,
                    "handoff": False,
                    "reply": " ".join(s for s in (hint, reply if asked else "") if s),
                    "secure": bool(pending and not asked),
                    "pending": [key for key in pending if key in specs]}
        finally:
            transaction.set_rollback(True)


@endpoint("GET", "POST")
def dialogue(request, data, tenant, code):
    actor = member(request, tenant, admin=True)
    action = data.get("action")
    query = Profile.objects.filter(tenant=tenant, code=code)
    if request.method == "POST" and action in ("save", "publish"):
        query = query.select_for_update()
    obj = query.get()
    try:
        require("phrases" not in obj.draft, "profile_migration_required")
        if request.method == "GET":
            return describe(obj)
        require(action in ("check", "save", "publish"), "editor.action")
        common = {"action", "revision"}
        extra = {"check": {"settings", "facts", "suggested"}, "save": {"settings"}, "publish": set()}
        keys(data, common | extra[action], "editor.request")
        if type(data["revision"]) is not int or data["revision"] != obj.draft_revision:
            raise Conflict("stale_draft")
        command = {"action": action, "revision": obj.draft_revision}
        if action == "publish":
            summary = describe(obj)
            require(summary["publishable"], "editor.unseen_changes")
            require(not summary["published"], "editor.already_published")
        else:
            command["config"] = configured(obj, data["settings"])
            if action == "check":
                obj.draft = command["config"]
                return preview(obj, actor, data["facts"], data["suggested"])
        return describe(studio.change(tenant, actor, code, command))
    except ValueError as error:
        raise ProfileError(str(error)[:160]) from None

